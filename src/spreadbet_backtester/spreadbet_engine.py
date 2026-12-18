"""Order-based backtest loop on top of :class:`SpreadBetAccount`.

The market-order engine (:mod:`engine`) only knows target stakes filled at
the next open. Strategies that work with resting stop/limit entries and
attached stop-loss/take-profit use this loop instead. Per bar ``t``:

1. ``account.on_bar(t)``: overnight funding, fill orders submitted after
   bar ``t-1`` (market at the open, stop/limit when the bar trades through),
   check stops and take-profits, mark to the close, margin close-out.
2. ``strategy.on_bar(t, account)`` sees the closed bar and the account
   state and returns new orders. They are submitted after the bar closed,
   so the earliest they can fill is bar ``t+1``. No look-ahead.

All costs (spread, slippage, stop slippage and gaps, financing, GSL premium,
margin) come from the account's :class:`CostConfig`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from .analytics import performance_metrics
from .costmodel import CostConfig, Order, SpreadBetAccount, to_quote_bar
from .costmodel.account import Fill, LedgerEntry, OrderStatus
from .costmodel.config import FinancingConfig, SlippageConfig, SpreadConfig
from .costmodel.model import CostModel, OrderKind
from .models import Bar, TradeRecord


class OrderStrategy(Protocol):
    """Sees each closed bar and the account; returns orders to submit (or None).

    Treat ``account`` as read-only: inspect ``positions`` and ``pending``,
    but let the loop submit the returned orders.
    """

    def on_bar(self, bar: Bar, account: SpreadBetAccount) -> Iterable[Order] | None: ...


@dataclass(frozen=True)
class SpreadBetResult:
    equity_curve: list[tuple[datetime, float]]
    trades: list[TradeRecord]
    fills: list[Fill]
    orders: list[Order]
    costs: dict[str, float]
    final_equity: float
    open_positions: int
    ledger: list[LedgerEntry] = field(default_factory=list)

    def metrics(self) -> dict[str, float]:
        m = performance_metrics(self.equity_curve, self.trades)
        m["orders_placed"] = float(len(self.orders))
        m["orders_filled"] = float(sum(o.status is OrderStatus.FILLED for o in self.orders))
        m["orders_expired"] = float(sum(o.status is OrderStatus.EXPIRED for o in self.orders))
        m["orders_rejected"] = float(sum(o.status is OrderStatus.REJECTED for o in self.orders))
        m["total_costs"] = sum(self.costs.values())
        return m


def zero_cost_config(config: CostConfig | None = None) -> CostConfig:
    """Same instrument and margin rules as ``config`` with spread, slippage and
    financing switched off, for a gross (costs off) comparison run."""
    base = config or CostConfig()
    return CostConfig(
        instrument=base.instrument,
        spread=SpreadConfig(mode="fixed", fixed_points=0.0, session_points={}),
        slippage=SlippageConfig(base_points=0.0, session_multipliers={}, vol_coefficient=0.0),
        financing=FinancingConfig(benchmark_rate=0.0, admin_fee=0.0),
        guaranteed_stop=base.guaranteed_stop,
        margin=base.margin,
        fills=base.fills,
    )


def _trades_from_fills(fills: list[Fill]) -> list[TradeRecord]:
    entries: dict[int, Fill] = {}
    trades = []
    for f in fills:
        if f.reason == "entry":
            entries[f.position_id] = f
            continue
        e = entries.pop(f.position_id)
        trades.append(
            TradeRecord(
                symbol="",
                direction=e.side.sign,
                entry_timestamp=e.timestamp,
                exit_timestamp=f.timestamp,
                stake=e.stake,
                entry_price=e.price,
                exit_price=f.price,
                entry_commission=0.0,
                exit_commission=0.0,
            )
        )
    return trades


def run_spreadbet_backtest(
    bars: Iterable[Bar],
    strategy_factory: Callable[[], OrderStrategy],
    config: CostConfig | None = None,
    initial_cash: float = 10_000.0,
    close_at_end: bool = True,
) -> SpreadBetResult:
    """Run a fresh strategy through a fresh :class:`SpreadBetAccount`."""
    account = SpreadBetAccount(CostModel(config), initial_cash=initial_cash)
    strategy = strategy_factory()
    last: Bar | None = None
    for bar in bars:
        if last is not None and bar.timestamp <= last.timestamp:
            raise ValueError("Bars must be in strictly increasing timestamp order")
        account.on_bar(to_quote_bar(bar))
        for order in strategy.on_bar(bar, account) or ():
            account.submit(order)
        last = bar

    if close_at_end and last is not None and account.positions:
        # Flatten at the last close (dealing price, market slippage) so the
        # trade list and equity agree.
        qb = to_quote_bar(last)
        for pos in list(account.positions.values()):
            bid, ask = account.model.quotes(qb)
            exit_side = pos.side.opposite
            slip = account.model.slippage_points(qb, OrderKind.MARKET)
            base = bid.close if exit_side.sign < 0 else ask.close
            account._exit(pos, qb, account.model.apply_slippage(base, exit_side, slip), slip, "end_of_data")
        account._mark_after_close(qb)

    return SpreadBetResult(
        equity_curve=account.equity_curve,
        trades=_trades_from_fills(account.fills),
        fills=account.fills,
        orders=account.orders,
        costs=account.cost_summary(),
        final_equity=account.equity,
        open_positions=len(account.positions),
        ledger=account.ledger,
    )


def resample_bars(bars: Iterable[Bar], minutes: int = 5) -> list[Bar]:
    """Aggregate bars into ``minutes``-minute bars aligned to the clock (e.g. 1m -> 5m).

    Each output bar keeps the bid/ask quote of its first input bar (the quote
    at its open). Use on bars from one symbol only.
    """
    width = timedelta(minutes=minutes)
    out: list[Bar] = []
    group: list[Bar] = []
    bucket = None

    def flush() -> None:
        if group:
            first = group[0]
            out.append(
                Bar(
                    timestamp=bucket,
                    symbol=first.symbol,
                    open=first.open,
                    high=max(b.high for b in group),
                    low=min(b.low for b in group),
                    close=group[-1].close,
                    volume=sum(b.volume for b in group),
                    bid=first.bid,
                    ask=first.ask,
                )
            )

    for bar in bars:
        epoch = bar.timestamp.replace(hour=0, minute=0, second=0, microsecond=0)
        start = epoch + ((bar.timestamp - epoch) // width) * width
        if start != bucket:
            flush()
            group, bucket = [], start
        group.append(bar)
    flush()
    return out
