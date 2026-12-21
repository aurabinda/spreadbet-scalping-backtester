"""Intraday mean reversion to the session VWAP.

Hypothesis: inside the trading session, index moves that stretch far from
the session's volume-weighted average price tend to partly snap back,
especially when the market is not trending.

Rules
1. Session VWAP restarts at ``vwap_reset`` local time each day.
2. When a bar closes more than ``band_atr`` x ATR above the VWAP, sell at that
   close with a limit order for the next bar (mirror for longs below).
   Optional filters: RSI beyond ``rsi_high``/``rsi_low``, ADX below
   ``adx_max`` (no fading strong trends), entry session windows.
3. Target: the VWAP level at the signal bar (``target="vwap"``) or
   ``risk_reward`` x risk (``target="rr"``). Stop ``stop_atr`` x ATR beyond entry.
4. Close after ``max_hold_bars`` and at ``flat_time``. One position at a time.

Limit entries do not slip in the cost model, but they only fill if the next
bar trades back to the level, so nothing is filled at a price the market
did not offer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import time, timedelta
from zoneinfo import ZoneInfo

from ..costmodel import Order, SpreadBetAccount
from ..costmodel.model import OrderKind, Side
from ..indicators import ADX, ATR, RSI, SessionVWAP
from ..models import Bar


def _hhmm(text: str) -> time:
    h, m = text.split(":")
    return time(int(h), int(m))


def _in_window(t: time, start: time, end: time) -> bool:
    return start <= t < end if start <= end else (t >= start or t < end)


@dataclass(frozen=True)
class VwapReversionParams:
    base_minutes: int = 5
    session_tz: str = "Europe/London"
    vwap_reset: str = "00:00"
    entry_sessions: tuple[tuple[str, str], ...] | None = None
    flat_time: str | None = "20:55"
    atr_period: int = 14
    band_atr: float = 2.0
    stop_atr: float = 1.5
    target: str = "vwap"  # "vwap" | "rr"
    risk_reward: float = 1.0
    min_reward_risk: float = 0.5  # skip VWAP targets closer than this x risk
    rsi_period: int = 14
    rsi_high: float | None = None
    rsi_low: float | None = None
    adx_period: int = 14
    adx_max: float | None = None
    max_hold_bars: int | None = None
    max_cost_to_risk: float | None = None
    cost_estimate_points: float = 0.0
    min_stop_points: float = 2.0
    risk_pct: float = 0.0025
    risk_capital: str = "equity"
    allow_long: bool = True
    allow_short: bool = True

    def __post_init__(self) -> None:
        if self.target not in ("vwap", "rr"):
            raise ValueError("target must be vwap or rr")


@dataclass
class VwapReversionStrategy:
    params: VwapReversionParams = field(default_factory=VwapReversionParams)
    stats: dict[str, int] = field(
        default_factory=lambda: {"signals": 0, "orders": 0, "skipped_filter": 0, "skipped_cost": 0,
                                 "time_exits": 0, "flat_exits": 0},
        init=False,
    )

    def __post_init__(self) -> None:
        p = self.params
        self._tz = ZoneInfo(p.session_tz)
        self._atr, self._adx, self._rsi = ATR(p.atr_period), ADX(p.adx_period), RSI(p.rsi_period)
        self._vwap = SessionVWAP(p.session_tz, _hhmm(p.vwap_reset))
        self._sessions = [(_hhmm(a), _hhmm(b)) for a, b in (p.entry_sessions or ())]
        self._flat = _hhmm(p.flat_time) if p.flat_time else None
        self._held: dict[int, int] = {}

    def on_bar(self, bar: Bar, account: SpreadBetAccount) -> list[Order]:
        p = self.params
        atr = self._atr.update(bar.high, bar.low, bar.close)
        adx = self._adx.update(bar.high, bar.low, bar.close)
        rsi = self._rsi.update(bar.close)
        vwap = self._vwap.update(bar.timestamp, bar.high, bar.low, bar.close, bar.volume)
        local = (bar.timestamp + timedelta(minutes=p.base_minutes)).astimezone(self._tz).time()
        flat = self._flat is not None and _in_window(
            local, self._flat, time((self._flat.hour + 1) % 24, self._flat.minute))

        out: list[Order] = []
        closing = {o.close_position_id for o in account.pending if o.close_position_id is not None}
        for pid, pos in list(account.positions.items()):
            self._held[pid] = self._held.get(pid, 0) + 1
            if pid in closing:
                continue
            if flat or (p.max_hold_bars is not None and self._held[pid] >= p.max_hold_bars):
                self.stats["flat_exits" if flat else "time_exits"] += 1
                out.append(Order(pos.side.opposite, pos.stake, close_position_id=pid, tag="exit"))
        if out or account.positions or account.pending or atr is None or flat:
            return out

        stretch = (bar.close - vwap) / atr if atr > 0 else 0.0
        if abs(stretch) < p.band_atr:
            return out
        d = -1 if stretch > 0 else 1  # fade the move
        if (d > 0 and not p.allow_long) or (d < 0 and not p.allow_short):
            return out
        self.stats["signals"] += 1

        if self._sessions and not any(_in_window(local, a, b) for a, b in self._sessions):
            self.stats["skipped_filter"] += 1
            return out
        if p.adx_max is not None and (adx is None or adx > p.adx_max):
            self.stats["skipped_filter"] += 1
            return out
        if d < 0 and p.rsi_high is not None and (rsi is None or rsi < p.rsi_high):
            self.stats["skipped_filter"] += 1
            return out
        if d > 0 and p.rsi_low is not None and (rsi is None or rsi > p.rsi_low):
            self.stats["skipped_filter"] += 1
            return out

        to_pts, to_px = account.model.to_points, account.model.to_price
        level = bar.close
        risk = to_pts(atr * p.stop_atr)
        if risk < p.min_stop_points:
            self.stats["skipped_filter"] += 1
            return out
        if p.max_cost_to_risk is not None and p.cost_estimate_points / risk > p.max_cost_to_risk:
            self.stats["skipped_cost"] += 1
            return out
        if p.target == "vwap":
            reward = to_pts(abs(vwap - level))
            if reward < p.min_reward_risk * risk:
                self.stats["skipped_filter"] += 1
                return out
            tp = vwap
        else:
            tp = level + d * to_px(p.risk_reward * risk)
        cash = account.equity if p.risk_capital == "equity" else account.initial_cash
        self.stats["orders"] += 1
        out.append(Order(Side.BUY if d > 0 else Side.SELL, p.risk_pct * cash / risk, OrderKind.LIMIT,
                         price=level, stop_loss=level - d * to_px(risk), take_profit=tp,
                         expires_after_bars=1, tag="fade_long" if d > 0 else "fade_short"))
        return out
