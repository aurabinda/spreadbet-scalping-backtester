"""Opening range breakout (ORB) for index cash opens.

Rules
1. Build the range from the first ``range_minutes`` after ``session_open``
   (local time, e.g. 14:30 UK for the US cash open, 08:00 UK for Xetra).
2. When the range is complete, place a buy stop above its high and a sell
   stop below its low (one-cancels-other: once one fills, the other is
   cancelled on the next bar close).
3. Stop: the other side of the range (``stop_mode="range"``), the range
   midpoint (``"mid"``) or ``atr_stop_mult`` x ATR. Target ``risk_reward`` x risk.
4. Entries expire at ``entry_until``; open trades close at ``flat_time``.
5. One breakout trade per day.

Optional filters: range width in ATRs, a higher-timeframe EMA trend filter,
and a cost-to-risk cap. Orders only use closed bars and fill from the next
bar on. If both stops trigger inside one bar the account fills both; this is
rare on 1-5 minute bars and shows up as two trades that day.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..costmodel import Order, SpreadBetAccount
from ..costmodel.account import OrderStatus
from ..costmodel.model import OrderKind, Side
from ..indicators import ATR, HigherTimeframeEMA
from ..models import Bar


def _hhmm(text: str) -> time:
    h, m = text.split(":")
    return time(int(h), int(m))


@dataclass(frozen=True)
class OpeningRangeParams:
    base_minutes: int = 5
    session_tz: str = "Europe/London"
    session_open: str = "14:30"
    range_minutes: int = 15
    entry_until: str = "16:30"
    flat_time: str | None = "20:55"
    entry_buffer_points: float = 0.0
    stop_mode: str = "range"  # "range" | "mid" | "atr"
    atr_period: int = 14
    atr_stop_mult: float = 1.0
    stop_buffer_points: float = 0.0
    risk_reward: float | None = 2.0
    min_range_atr: float | None = None  # skip days whose range is narrower than this x ATR
    max_range_atr: float | None = None  # ...or wider than this x ATR
    htf_minutes: int | None = None  # trend filter: only break in the HTF EMA's direction
    htf_period: int = 50
    max_cost_to_risk: float | None = None
    cost_estimate_points: float = 0.0
    min_stop_points: float = 2.0
    risk_pct: float = 0.0025
    risk_capital: str = "equity"
    allow_long: bool = True
    allow_short: bool = True

    def __post_init__(self) -> None:
        if self.stop_mode not in ("range", "mid", "atr"):
            raise ValueError("stop_mode must be range, mid or atr")
        if self.range_minutes % self.base_minutes:
            raise ValueError("range_minutes must be a multiple of base_minutes")


@dataclass
class OpeningRangeStrategy:
    params: OpeningRangeParams = field(default_factory=OpeningRangeParams)
    stats: dict[str, int] = field(
        default_factory=lambda: {"days": 0, "ranges": 0, "skipped_filter": 0, "skipped_cost": 0,
                                 "orders": 0, "oco_cancels": 0, "flat_exits": 0},
        init=False,
    )

    def __post_init__(self) -> None:
        p = self.params
        self._tz = ZoneInfo(p.session_tz)
        self._open, self._until = _hhmm(p.session_open), _hhmm(p.entry_until)
        self._flat = _hhmm(p.flat_time) if p.flat_time else None
        self._atr = ATR(p.atr_period)
        self._htf = HigherTimeframeEMA(p.htf_period, p.htf_minutes) if p.htf_minutes else None
        self._day: date | None = None
        self._hi = self._lo = None
        self._done = False
        self._working: list[Order] = []

    def _local_close(self, bar: Bar) -> datetime:
        return (bar.timestamp + timedelta(minutes=self.params.base_minutes)).astimezone(self._tz)

    def on_bar(self, bar: Bar, account: SpreadBetAccount) -> list[Order]:
        p = self.params
        self._atr.update(bar.high, bar.low, bar.close)
        if self._htf is not None:
            self._htf.update(bar.timestamp, bar.close, p.base_minutes)
        end = self._local_close(bar)
        out: list[Order] = []

        if end.date() != self._day:
            self._day, self._hi, self._lo, self._done = end.date(), None, None, False
            self.stats["days"] += 1

        # One-cancels-other and entry expiry.
        live = [o for o in self._working if o.status is OrderStatus.PENDING]
        if live and (account.positions or end.time() >= self._until):
            for o in live:
                account.cancel(o.id)
                self.stats["oco_cancels"] += bool(account.positions)
            live = []
        self._working = live

        # Flat time.
        if self._flat is not None and end.time() >= self._flat:
            pending_close = {o.close_position_id for o in account.pending}
            for pid, pos in list(account.positions.items()):
                if pid not in pending_close:
                    self.stats["flat_exits"] += 1
                    out.append(Order(pos.side.opposite, pos.stake, close_position_id=pid, tag="flat_time"))

        # Build the range.
        open_dt = datetime.combine(end.date(), self._open, self._tz)
        range_end = open_dt + timedelta(minutes=p.range_minutes)
        bar_start = end - timedelta(minutes=p.base_minutes)
        if not self._done and open_dt <= bar_start and end <= range_end:
            self._hi = bar.high if self._hi is None else max(self._hi, bar.high)
            self._lo = bar.low if self._lo is None else min(self._lo, bar.low)
            if end == range_end:
                self._done = True
                self.stats["ranges"] += 1
                if not account.positions:
                    out += self._entries(bar, account)
        return out

    def _entries(self, bar: Bar, account: SpreadBetAccount) -> list[Order]:
        p = self.params
        hi, lo, atr = self._hi, self._lo, self._atr.value
        if hi is None or lo is None or atr is None:
            return []
        width = hi - lo
        if (p.min_range_atr is not None and width < p.min_range_atr * atr) or (
                p.max_range_atr is not None and width > p.max_range_atr * atr):
            self.stats["skipped_filter"] += 1
            return []
        point = account.model.to_price
        bars_left = max(1, int((datetime.combine(date.min, self._until)
                                - datetime.combine(date.min, self._local_close(bar).time())
                                ).total_seconds() // (60 * p.base_minutes)))
        orders = []
        for d, allowed in ((1, p.allow_long), (-1, p.allow_short)):
            if not allowed:
                continue
            if self._htf is not None:
                v, sl = self._htf.value, self._htf.slope
                if v is None or sl is None or (bar.close - v) * d <= 0 or sl * d <= 0:
                    self.stats["skipped_filter"] += 1
                    continue
            level = hi + point(p.entry_buffer_points) if d > 0 else lo - point(p.entry_buffer_points)
            if p.stop_mode == "range":
                stop = (lo if d > 0 else hi) - d * point(p.stop_buffer_points)
            elif p.stop_mode == "mid":
                stop = (hi + lo) / 2 - d * point(p.stop_buffer_points)
            else:
                stop = level - d * atr * p.atr_stop_mult
            risk = account.model.to_points(abs(level - stop))
            if risk < p.min_stop_points:
                self.stats["skipped_filter"] += 1
                continue
            if p.max_cost_to_risk is not None and p.cost_estimate_points / risk > p.max_cost_to_risk:
                self.stats["skipped_cost"] += 1
                continue
            capital = account.equity if p.risk_capital == "equity" else account.initial_cash
            tp = level + d * point(p.risk_reward * risk) if p.risk_reward else None
            o = Order(Side.BUY if d > 0 else Side.SELL, p.risk_pct * capital / risk, OrderKind.STOP,
                      price=level, stop_loss=stop, take_profit=tp, expires_after_bars=bars_left,
                      tag="orb_long" if d > 0 else "orb_short")
            orders.append(o)
        self._working = orders
        self.stats["orders"] += len(orders)
        return orders
