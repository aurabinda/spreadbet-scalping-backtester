"""Pure cost calculations: spread, slippage, financing, GSL premium, margin.

Nothing here holds state, so each piece can be unit tested and reused by
whatever engine/broker the scaffold provides.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from enum import Enum
from zoneinfo import ZoneInfo

from .config import CostConfig


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1

    @property
    def opposite(self) -> "Side":
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderKind(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    GUARANTEED_STOP = "guaranteed_stop"


@dataclass(frozen=True)
class QuoteBar:
    """One intraday bar. Mid OHLC is required; bid/ask OHLC are optional.

    ``timestamp`` is the bar's open time. A naive timestamp is read as UTC.
    If any bid/ask field is missing the spread model builds it from the mid.
    """

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    bid_open: float | None = None
    bid_high: float | None = None
    bid_low: float | None = None
    bid_close: float | None = None
    ask_open: float | None = None
    ask_high: float | None = None
    ask_low: float | None = None
    ask_close: float | None = None

    @property
    def has_quotes(self) -> bool:
        return None not in (
            self.bid_open, self.bid_high, self.bid_low, self.bid_close,
            self.ask_open, self.ask_high, self.ask_low, self.ask_close,
        )


@dataclass(frozen=True)
class SideQuotes:
    """OHLC for one side of the book (what you would deal at)."""

    open: float
    high: float
    low: float
    close: float


class CostModel:
    """Applies a :class:`CostConfig` to bars and positions."""

    def __init__(self, config: CostConfig | None = None) -> None:
        self.config = config or CostConfig()
        self._tz = ZoneInfo(self.config.instrument.timezone)

    # ------------------------------------------------------------------ time
    def local_time(self, ts: datetime) -> datetime:
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts.astimezone(self._tz)

    def session_of(self, ts: datetime) -> str | None:
        t = self.local_time(ts).time()
        for window in self.config.instrument.sessions:
            if window.contains(t):
                return window.name
        return None

    # ---------------------------------------------------------------- points
    def to_points(self, price_distance: float) -> float:
        return price_distance / self.config.instrument.point_size

    def to_price(self, points: float) -> float:
        return points * self.config.instrument.point_size

    def pnl(self, side: Side, stake: float, entry: float, exit: float) -> float:
        """Profit in £ for ``stake`` £/point."""
        return side.sign * stake * self.to_points(exit - entry)

    def notional(self, stake: float, price: float) -> float:
        return abs(stake) * self.to_points(price)

    def round_stake(self, stake: float) -> float:
        """Round down to the stake step; 0 if below the minimum stake."""
        inst = self.config.instrument
        steps = int(abs(stake) / inst.stake_step + 1e-9)
        rounded = round(steps * inst.stake_step, 10)
        return rounded if rounded >= inst.min_stake else 0.0

    # ---------------------------------------------------------------- spread
    def spread_points(self, bar: QuoteBar) -> float:
        """Dealing spread in points for this bar (constant within the bar)."""
        cfg = self.config.spread
        if cfg.mode == "quoted" and bar.has_quotes:
            raw = self.to_points(bar.ask_open - bar.bid_open)  # type: ignore[operator]
        else:
            session = self.session_of(bar.timestamp)
            raw = cfg.session_points.get(session, cfg.fixed_points) if session else cfg.fixed_points
        return max(raw + cfg.markup_points, cfg.min_points)

    def quotes(self, bar: QuoteBar) -> tuple[SideQuotes, SideQuotes]:
        """(bid, ask) OHLC after applying the spread model."""
        cfg = self.config.spread
        if cfg.mode == "quoted" and bar.has_quotes:
            raw = self.to_points(bar.ask_open - bar.bid_open)  # type: ignore[operator]
            # Widen symmetrically if markup/min_points apply.
            extra = self.to_price(max(raw + cfg.markup_points, cfg.min_points) - raw) / 2
            bid = SideQuotes(bar.bid_open - extra, bar.bid_high - extra,  # type: ignore[operator]
                             bar.bid_low - extra, bar.bid_close - extra)  # type: ignore[operator]
            ask = SideQuotes(bar.ask_open + extra, bar.ask_high + extra,  # type: ignore[operator]
                             bar.ask_low + extra, bar.ask_close + extra)  # type: ignore[operator]
            return bid, ask
        half = self.to_price(self.spread_points(bar)) / 2
        bid = SideQuotes(bar.open - half, bar.high - half, bar.low - half, bar.close - half)
        ask = SideQuotes(bar.open + half, bar.high + half, bar.low + half, bar.close + half)
        return bid, ask

    def dealing_quotes(self, bar: QuoteBar, side: Side) -> SideQuotes:
        """Buys deal on the ask, sells on the bid."""
        bid, ask = self.quotes(bar)
        return ask if side is Side.BUY else bid

    # -------------------------------------------------------------- slippage
    def slippage_points(self, bar: QuoteBar, kind: OrderKind) -> float:
        """Adverse slippage in points for an order of ``kind`` filling in ``bar``."""
        if kind in (OrderKind.LIMIT, OrderKind.GUARANTEED_STOP):
            return 0.0
        cfg = self.config.slippage
        session = self.session_of(bar.timestamp)
        mult = cfg.session_multipliers.get(session, 1.0) if session else 1.0
        bar_range = self.to_points(bar.high - bar.low)
        slip = cfg.base_points * mult + cfg.vol_coefficient * bar_range
        slip *= cfg.stop_multiplier if kind is OrderKind.STOP else cfg.market_multiplier
        if cfg.max_points is not None:
            slip = min(slip, cfg.max_points)
        return max(slip, 0.0)

    def apply_slippage(self, price: float, side: Side, points: float) -> float:
        """Move ``price`` against the trader by ``points``."""
        return price + side.sign * self.to_price(points)

    # ------------------------------------------------------------- financing
    def rollover_days(self, start: datetime, end: datetime) -> int:
        """Funding days charged for holding from ``start`` to ``end``.

        Counts each rollover time in the half-open interval (start, end],
        with the weekend multiplier on the configured weekday.
        """
        if end <= start:
            return 0
        cfg = self.config.financing
        s, e = self.local_time(start), self.local_time(end)
        days = 0
        d: date = s.date()
        while d <= e.date():
            roll = datetime.combine(d, cfg.rollover_time, tzinfo=self._tz)
            if s < roll <= e and d.weekday() not in cfg.no_rollover_weekdays:
                is_weekend_day = cfg.weekend_weekday is not None and d.weekday() == cfg.weekend_weekday
                days += cfg.weekend_multiplier if is_weekend_day else 1
            d += timedelta(days=1)
        return days

    def financing_cost(self, side: Side, stake: float, price: float, days: int) -> float:
        """£ cost of overnight funding (positive = you pay, negative = you receive)."""
        if days <= 0:
            return 0.0
        cfg = self.config.financing
        notional = self.notional(stake, price)
        if side is Side.BUY:
            return notional * cfg.long_rate() * days / cfg.day_count
        return -notional * cfg.short_rate() * days / cfg.day_count

    # ------------------------------------------------------------------- GSL
    def gsl_premium(self, stake: float) -> float:
        return abs(stake) * self.config.guaranteed_stop.premium_points

    # ---------------------------------------------------------------- margin
    def initial_margin(self, stake: float, price: float, gsl_distance_points: float | None = None) -> float:
        """Margin required to open ``stake`` at ``price``.

        With a guaranteed stop and ``gsl_caps_margin`` the margin is the
        smaller of the normal margin and the guaranteed maximum loss.
        """
        normal = self.notional(stake, price) * self.config.margin.margin_factor
        if gsl_distance_points is not None and self.config.margin.gsl_caps_margin:
            capped = abs(stake) * gsl_distance_points + self.gsl_premium(stake)
            return min(normal, capped)
        return normal
