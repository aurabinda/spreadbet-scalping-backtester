"""A spread betting account that applies the cost model bar by bar.

This is the small interface meant to plug into the engine:

    account = SpreadBetAccount(CostModel(config), initial_cash=10_000)
    for bar in bars:
        fills = account.on_bar(bar)       # fills orders submitted earlier
        ...strategy looks at bar, then:
        account.submit(Order(Side.BUY, stake=2.0, stop_distance=10, take_profit_distance=15))

Orders submitted after seeing bar t are first eligible on bar t+1, so the
account never fills on the bar that produced the signal.

Order of events inside ``on_bar``:
1. Overnight funding for any rollover between the previous bar and this one.
2. Pending orders (closes first, then entries) try to fill. Entries pass a
   margin check at fill time; failures are rejected.
3. Stops and take-profits of open positions are checked, including positions
   opened earlier in this same bar.
4. Positions are marked to the closing dealing price (bid for longs, ask for
   shorts) and the equity curve is updated.
5. If equity is below ``close_out_level`` of margin in use, every position is
   closed at the bar's close (market slippage applied).
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from .model import CostModel, OrderKind, QuoteBar, Side
from .orders import gapped_through, try_fill


class OrderStatus(str, Enum):
    PENDING = "pending"
    FILLED = "filled"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


@dataclass
class Order:
    """An entry order (market/limit/stop) with optional attached stop and limit.

    Give the stop/take-profit either as an absolute price (``stop_loss``,
    ``take_profit``) or as a distance in points from the fill
    (``stop_distance``, ``take_profit_distance``).
    Set ``close_position_id`` to make a market order that closes a position.
    """

    side: Side
    stake: float = 0.0
    kind: OrderKind = OrderKind.MARKET
    price: float | None = None
    stop_loss: float | None = None
    stop_distance: float | None = None
    guaranteed_stop: bool = False
    take_profit: float | None = None
    take_profit_distance: float | None = None
    close_position_id: int | None = None
    expires_after_bars: int | None = None
    tag: str = ""
    id: int = 0
    status: OrderStatus = OrderStatus.PENDING
    reject_reason: str = ""
    _bars_seen: int = 0


@dataclass
class Position:
    id: int
    side: Side
    stake: float
    entry_price: float
    entry_time: datetime
    stop_level: float | None
    guaranteed: bool
    take_profit: float | None
    last_funded: datetime
    tag: str = ""
    gsl_premium_paid: bool = False
    financing_paid: float = 0.0


@dataclass(frozen=True)
class Fill:
    timestamp: datetime
    position_id: int
    order_id: int | None
    side: Side
    stake: float
    price: float
    reason: str  # "entry", "close", "stop", "guaranteed_stop", "take_profit", "margin_close_out"
    spread_cost: float
    slippage_cost: float
    realised_pnl: float = 0.0


@dataclass(frozen=True)
class LedgerEntry:
    timestamp: datetime
    kind: str  # "pnl", "financing", "gsl_premium"
    amount: float  # signed change to cash
    position_id: int


@dataclass
class SpreadBetAccount:
    model: CostModel
    initial_cash: float = 10_000.0
    cash: float = field(init=False)
    equity: float = field(init=False)
    positions: dict[int, Position] = field(default_factory=dict, init=False)
    pending: list[Order] = field(default_factory=list, init=False)
    orders: list[Order] = field(default_factory=list, init=False)
    fills: list[Fill] = field(default_factory=list, init=False)
    ledger: list[LedgerEntry] = field(default_factory=list, init=False)
    equity_curve: list[tuple[datetime, float]] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self.cash = self.initial_cash
        self.equity = self.initial_cash
        self._ids = itertools.count(1)
        self._last_bar: QuoteBar | None = None

    # ------------------------------------------------------------ interface
    def submit(self, order: Order) -> Order:
        order.id = next(self._ids)
        self.orders.append(order)
        if order.close_position_id is None:
            order.stake = self.model.round_stake(order.stake)
            if order.stake <= 0:
                return self._reject(order, "stake below minimum")
            if order.kind not in (OrderKind.MARKET, OrderKind.LIMIT, OrderKind.STOP):
                return self._reject(order, "entry must be market, limit or stop")
            if order.kind is not OrderKind.MARKET and order.price is None:
                return self._reject(order, "limit/stop entry needs a price")
        elif order.close_position_id not in self.positions:
            return self._reject(order, "unknown position")
        self.pending.append(order)
        return order

    def close(self, position_id: int, tag: str = "") -> Order:
        pos = self.positions[position_id]
        return self.submit(Order(pos.side.opposite, pos.stake, close_position_id=position_id, tag=tag))

    def close_all(self) -> list[Order]:
        return [self.close(pid) for pid in list(self.positions)]

    def cancel(self, order_id: int) -> None:
        for o in list(self.pending):
            if o.id == order_id:
                o.status = OrderStatus.CANCELLED
                self.pending.remove(o)

    def margin_in_use(self, mid: float | None = None) -> float:
        total = 0.0
        for p in self.positions.values():
            price = mid if mid is not None else p.entry_price
            total += self.model.initial_margin(p.stake, price, self._gsl_distance(p))
        return total

    def on_bar(self, bar: QuoteBar) -> list[Fill]:
        start = len(self.fills)
        self._fund(bar)
        self._process_pending(bar)
        self._check_exits(bar)
        self._mark(bar)
        self._margin_close_out(bar)
        self._last_bar = bar
        return self.fills[start:]

    def cost_summary(self) -> dict[str, float]:
        """Total £ paid per cost type (positive = cost)."""
        return {
            "spread": sum(f.spread_cost for f in self.fills),
            "slippage": sum(f.slippage_cost for f in self.fills),
            "financing": -sum(e.amount for e in self.ledger if e.kind == "financing"),
            "gsl_premium": -sum(e.amount for e in self.ledger if e.kind == "gsl_premium"),
        }

    # ------------------------------------------------------------ internals
    def _reject(self, order: Order, reason: str) -> Order:
        order.status = OrderStatus.REJECTED
        order.reject_reason = reason
        if order in self.pending:
            self.pending.remove(order)
        return order

    def _book(self, ts: datetime, kind: str, amount: float, pid: int) -> None:
        self.cash += amount
        self.ledger.append(LedgerEntry(ts, kind, amount, pid))

    def _gsl_distance(self, p: Position) -> float | None:
        if not p.guaranteed or p.stop_level is None:
            return None
        return abs(self.model.to_points(p.entry_price - p.stop_level))

    def _fund(self, bar: QuoteBar) -> None:
        prev_mid = self._last_bar.close if self._last_bar else None
        for p in self.positions.values():
            days = self.model.rollover_days(p.last_funded, bar.timestamp)
            if days:
                price = prev_mid if prev_mid is not None else p.entry_price
                cost = self.model.financing_cost(p.side, p.stake, price, days)
                p.financing_paid += cost
                self._book(bar.timestamp, "financing", -cost, p.id)
            p.last_funded = bar.timestamp

    def _process_pending(self, bar: QuoteBar) -> None:
        closes = [o for o in self.pending if o.close_position_id is not None]
        entries = [o for o in self.pending if o.close_position_id is None]
        for order in closes:
            self.pending.remove(order)
            pos = self.positions.get(order.close_position_id)  # type: ignore[arg-type]
            if pos is None:
                self._reject(order, "position already closed")
                continue
            fill = try_fill(self.model, bar, pos.side.opposite, OrderKind.MARKET)
            assert fill is not None
            order.status = OrderStatus.FILLED
            self._exit(pos, bar, fill.price, fill.slippage_points, "close", order.id)

        for order in entries:
            fill = try_fill(self.model, bar, order.side, order.kind, order.price)
            if fill is None:
                order._bars_seen += 1
                if order.expires_after_bars is not None and order._bars_seen >= order.expires_after_bars:
                    order.status = OrderStatus.EXPIRED
                    self.pending.remove(order)
                continue
            self.pending.remove(order)
            self._enter(order, bar, fill.price, fill.slippage_points)

    def _enter(self, order: Order, bar: QuoteBar, price: float, slip: float) -> None:
        m = self.model
        sign = order.side.sign
        stop = order.stop_loss
        if stop is None and order.stop_distance is not None:
            stop = price - sign * m.to_price(order.stop_distance)
        tp = order.take_profit
        if tp is None and order.take_profit_distance is not None:
            tp = price + sign * m.to_price(order.take_profit_distance)

        gsl_dist = None
        if order.guaranteed_stop:
            if stop is None:
                self._reject(order, "guaranteed stop needs a stop level")
                return
            gsl_dist = abs(m.to_points(price - stop))
            if gsl_dist < m.config.guaranteed_stop.min_distance_points:
                self._reject(order, "guaranteed stop closer than minimum distance")
                return

        required = m.initial_margin(order.stake, price, gsl_dist)
        free = self.equity - self.margin_in_use()
        if required > free:
            self._reject(order, f"insufficient margin: need {required:.2f}, free {free:.2f}")
            return

        pid = order.id
        pos = Position(pid, order.side, order.stake, price, bar.timestamp, stop,
                       order.guaranteed_stop, tp, last_funded=bar.timestamp, tag=order.tag)
        self.positions[pid] = pos
        order.status = OrderStatus.FILLED
        half_spread = m.spread_points(bar) / 2
        self.fills.append(Fill(bar.timestamp, pid, order.id, order.side, order.stake, price, "entry",
                               spread_cost=half_spread * order.stake, slippage_cost=slip * order.stake))
        if order.guaranteed_stop and not m.config.guaranteed_stop.charge_on_trigger_only:
            self._book(bar.timestamp, "gsl_premium", -m.gsl_premium(order.stake), pid)
            pos.gsl_premium_paid = True

    def _exit(self, pos: Position, bar: QuoteBar, price: float, slip: float, reason: str,
              order_id: int | None = None) -> None:
        m = self.model
        pnl = m.pnl(pos.side, pos.stake, pos.entry_price, price)
        self._book(bar.timestamp, "pnl", pnl, pos.id)
        if reason == "guaranteed_stop" and not pos.gsl_premium_paid:
            self._book(bar.timestamp, "gsl_premium", -m.gsl_premium(pos.stake), pos.id)
            pos.gsl_premium_paid = True
        half_spread = m.spread_points(bar) / 2
        self.fills.append(Fill(bar.timestamp, pos.id, order_id, pos.side.opposite, pos.stake, price, reason,
                               spread_cost=half_spread * pos.stake, slippage_cost=slip * pos.stake,
                               realised_pnl=pnl))
        del self.positions[pos.id]

    def _check_exits(self, bar: QuoteBar) -> None:
        m = self.model
        prefer_stop = m.config.fills.same_bar_priority == "stop_first"
        for pos in list(self.positions.values()):
            exit_side = pos.side.opposite
            stop_kind = OrderKind.GUARANTEED_STOP if pos.guaranteed else OrderKind.STOP
            stop_fill = (try_fill(m, bar, exit_side, stop_kind, pos.stop_level)
                         if pos.stop_level is not None else None)
            tp_fill = (try_fill(m, bar, exit_side, OrderKind.LIMIT, pos.take_profit)
                       if pos.take_profit is not None else None)
            if stop_fill and tp_fill:
                # A gap through one level at the open decides it; otherwise use the priority rule.
                if gapped_through(m, bar, exit_side, OrderKind.LIMIT, pos.take_profit):  # type: ignore[arg-type]
                    use_stop = False
                elif gapped_through(m, bar, exit_side, OrderKind.STOP, pos.stop_level):  # type: ignore[arg-type]
                    use_stop = True
                else:
                    use_stop = prefer_stop
                if use_stop:
                    tp_fill = None
                else:
                    stop_fill = None
            if stop_fill:
                self._exit(pos, bar, stop_fill.price, stop_fill.slippage_points,
                           "guaranteed_stop" if pos.guaranteed else "stop")
            elif tp_fill:
                self._exit(pos, bar, tp_fill.price, 0.0, "take_profit")

    def _mark(self, bar: QuoteBar) -> None:
        bid, ask = self.model.quotes(bar)
        unrealised = 0.0
        for p in self.positions.values():
            mark = bid.close if p.side is Side.BUY else ask.close
            unrealised += self.model.pnl(p.side, p.stake, p.entry_price, mark)
        self.equity = self.cash + unrealised
        self.equity_curve.append((bar.timestamp, self.equity))

    def _margin_close_out(self, bar: QuoteBar) -> None:
        if not self.positions:
            return
        used = self.margin_in_use(bar.close)
        if self.equity >= self.model.config.margin.close_out_level * used:
            return
        bid, ask = self.model.quotes(bar)
        for pos in list(self.positions.values()):
            exit_side = pos.side.opposite
            base = bid.close if exit_side is Side.SELL else ask.close
            slip = self.model.slippage_points(bar, OrderKind.MARKET)
            price = self.model.apply_slippage(base, exit_side, slip)
            if pos.guaranteed and pos.stop_level is not None:
                # A guaranteed stop caps the loss even in a close-out.
                price = max(price, pos.stop_level) if exit_side is Side.SELL else min(price, pos.stop_level)
            self._exit(pos, bar, price, slip, "margin_close_out")
        self._mark_after_close(bar)

    def _mark_after_close(self, bar: QuoteBar) -> None:
        self.equity = self.cash
        self.equity_curve[-1] = (bar.timestamp, self.equity)
