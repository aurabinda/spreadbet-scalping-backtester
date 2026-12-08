"""Event loop with next-bar execution.

Ordering on every bar ``t``:

1. Charge holding costs for the position carried from ``t-1`` into ``t``.
2. Fill orders queued at the close of bar ``t-1`` at bar ``t``'s open.
3. Give the closed bar ``t`` to the strategy; queue any resulting order.
4. Mark equity at bar ``t``'s close.

A signal can therefore never be filled at a price from the bar that
produced it. (The engine this was ported from filled at the same bar's
open, which leaked the bar's close into the fill.)
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from .execution import SimulatedBroker
from .models import Bar, FillEvent, OrderEvent, Side, TradeRecord
from .portfolio import Portfolio
from .strategy import Strategy

EquityCurve = list[tuple[datetime, float]]


@dataclass
class _OpenLot:
    direction: int
    stake: float
    price: float
    timestamp: datetime
    commission: float


@dataclass
class BacktestEngine:
    strategy: Strategy
    portfolio: Portfolio
    broker: SimulatedBroker = field(default_factory=SimulatedBroker)
    equity_curve: EquityCurve = field(default_factory=list, init=False)
    fills: list[FillEvent] = field(default_factory=list, init=False)
    trades: list[TradeRecord] = field(default_factory=list, init=False)
    pending_orders: list[OrderEvent] = field(default_factory=list, init=False)
    _lots: dict[str, _OpenLot] = field(default_factory=dict, init=False)
    _last_bar: dict[str, Bar] = field(default_factory=dict, init=False)

    def run(self, bars: list[Bar]) -> EquityCurve:
        for bar in bars:
            previous = self._last_bar.get(bar.symbol)
            if previous is not None and bar.timestamp <= previous.timestamp:
                raise ValueError("Bars must be in strictly increasing timestamp order")

            self._charge_holding_cost(bar, previous)
            self._execute_pending(bar)

            signal = self.strategy.on_bar(bar)
            if signal is not None:
                self._queue(signal.symbol, signal.target_stake, bar.timestamp)

            self._last_bar[bar.symbol] = bar
            marks = {symbol: last.close for symbol, last in self._last_bar.items()}
            self.equity_curve.append((bar.timestamp, self.portfolio.equity(marks)))
        return self.equity_curve

    def _queue(self, symbol: str, target: float, timestamp: datetime) -> None:
        # A newer signal for the same symbol replaces an unfilled older one.
        self.pending_orders = [o for o in self.pending_orders if o.symbol != symbol]
        delta = target - self.portfolio.stake(symbol)
        if abs(delta) > 1e-12:
            side = Side.BUY if delta > 0 else Side.SELL
            self.pending_orders.append(OrderEvent(timestamp, symbol, side, abs(delta)))

    def _execute_pending(self, bar: Bar) -> None:
        remaining = []
        for order in self.pending_orders:
            if order.symbol != bar.symbol:
                remaining.append(order)
                continue
            fill = self.broker.fill(order, bar)
            self.portfolio.apply_fill(fill)
            self.fills.append(fill)
            self._record_trade(fill)
        self.pending_orders = remaining

    def _charge_holding_cost(self, bar: Bar, previous: Bar | None) -> None:
        stake = self.portfolio.stake(bar.symbol)
        if previous is None or stake == 0:
            return
        cost = self.broker.cost_model.holding_cost(
            bar.symbol, stake, previous.close, previous.timestamp, bar.timestamp
        )
        if cost:
            self.portfolio.charge(cost)

    def _record_trade(self, fill: FillEvent) -> None:
        direction = fill.side.sign
        stake = fill.stake
        commission = fill.commission
        lot = self._lots.get(fill.symbol)

        if lot is not None and lot.direction != direction:
            closed = min(lot.stake, stake)
            exit_commission = commission * closed / stake
            entry_commission = lot.commission * closed / lot.stake
            self.trades.append(
                TradeRecord(
                    symbol=fill.symbol,
                    direction=lot.direction,
                    entry_timestamp=lot.timestamp,
                    exit_timestamp=fill.timestamp,
                    stake=closed,
                    entry_price=lot.price,
                    exit_price=fill.price,
                    entry_commission=entry_commission,
                    exit_commission=exit_commission,
                )
            )
            lot.stake -= closed
            lot.commission -= entry_commission
            stake -= closed
            commission -= exit_commission
            if lot.stake <= 1e-12:
                del self._lots[fill.symbol]
                lot = None

        if stake <= 1e-12:
            return
        if lot is None:
            self._lots[fill.symbol] = _OpenLot(
                direction, stake, fill.price, fill.timestamp, commission
            )
        else:  # adding to a position in the same direction: average the entry
            total = lot.stake + stake
            lot.price = (lot.price * lot.stake + fill.price * stake) / total
            lot.stake = total
            lot.commission += commission


@dataclass(frozen=True)
class BacktestResult:
    equity_curve: EquityCurve
    fills: list[FillEvent]
    trades: list[TradeRecord]
    unfilled_orders: list[OrderEvent]
    total_commissions: float
    total_holding_costs: float


def run_backtest(
    bars: list[Bar],
    strategy_factory: Callable[[], Strategy],
    initial_cash: float = 10_000.0,
    broker: SimulatedBroker | None = None,
) -> BacktestResult:
    """Run a fresh strategy instance (no state leaks between runs)."""
    engine = BacktestEngine(
        strategy=strategy_factory(),
        portfolio=Portfolio(initial_cash),
        broker=broker or SimulatedBroker(),
    )
    engine.run(bars)
    return BacktestResult(
        equity_curve=engine.equity_curve,
        fills=engine.fills,
        trades=engine.trades,
        unfilled_orders=list(engine.pending_orders),
        total_commissions=engine.portfolio.total_commissions,
        total_holding_costs=engine.portfolio.total_holding_costs,
    )
