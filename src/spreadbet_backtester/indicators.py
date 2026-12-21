"""Streaming (bar-by-bar) technical indicators.

Each indicator is updated with a *closed* bar and returns its value
including that bar, the way a chart shows it. Nothing reads future bars, so
a strategy that calls ``update`` from ``on_bar`` stays free of look-ahead.
Values are ``None`` until enough bars have been seen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass
class EMA:
    """Exponential moving average seeded with the SMA of the first ``period`` values."""

    period: int
    value: float | None = field(default=None, init=False)
    _seed: list[float] = field(default_factory=list, init=False)

    def update(self, x: float) -> float | None:
        if self.value is None:
            self._seed.append(x)
            if len(self._seed) == self.period:
                self.value = sum(self._seed) / self.period
            return self.value
        a = 2.0 / (self.period + 1)
        self.value = a * x + (1 - a) * self.value
        return self.value


@dataclass
class Wilder:
    """Wilder's smoothing (RMA), seeded with the SMA of the first ``period`` values."""

    period: int
    value: float | None = field(default=None, init=False)
    _seed: list[float] = field(default_factory=list, init=False)

    def update(self, x: float) -> float | None:
        if self.value is None:
            self._seed.append(x)
            if len(self._seed) == self.period:
                self.value = sum(self._seed) / self.period
            return self.value
        self.value = (self.value * (self.period - 1) + x) / self.period
        return self.value


@dataclass
class ATR:
    """Average true range (Wilder)."""

    period: int = 14
    _rma: Wilder = field(init=False)
    _prev_close: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self._rma = Wilder(self.period)

    @property
    def value(self) -> float | None:
        return self._rma.value

    def update(self, high: float, low: float, close: float) -> float | None:
        pc = self._prev_close
        tr = high - low if pc is None else max(high - low, abs(high - pc), abs(low - pc))
        self._prev_close = close
        return self._rma.update(tr)


@dataclass
class ADX:
    """Average directional index (Wilder). ``value`` is ADX; ``plus_di``/``minus_di`` too."""

    period: int = 14
    plus_di: float | None = field(default=None, init=False)
    minus_di: float | None = field(default=None, init=False)
    _tr: Wilder = field(init=False)
    _pdm: Wilder = field(init=False)
    _mdm: Wilder = field(init=False)
    _adx: Wilder = field(init=False)
    _prev: tuple[float, float, float] | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self._tr, self._pdm, self._mdm, self._adx = (Wilder(self.period) for _ in range(4))

    @property
    def value(self) -> float | None:
        return self._adx.value

    def update(self, high: float, low: float, close: float) -> float | None:
        if self._prev is None:
            self._prev = (high, low, close)
            return None
        ph, pl, pc = self._prev
        self._prev = (high, low, close)
        up, down = high - ph, pl - low
        pdm = up if up > down and up > 0 else 0.0
        mdm = down if down > up and down > 0 else 0.0
        tr = max(high - low, abs(high - pc), abs(low - pc))
        atr, sp, sm = self._tr.update(tr), self._pdm.update(pdm), self._mdm.update(mdm)
        if atr is None or sp is None or sm is None or atr == 0:
            return self._adx.value
        self.plus_di, self.minus_di = 100 * sp / atr, 100 * sm / atr
        s = self.plus_di + self.minus_di
        dx = 0.0 if s == 0 else 100 * abs(self.plus_di - self.minus_di) / s
        return self._adx.update(dx)


@dataclass
class RSI:
    """Relative strength index (Wilder)."""

    period: int = 14
    _up: Wilder = field(init=False)
    _down: Wilder = field(init=False)
    _prev: float | None = field(default=None, init=False)
    value: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self._up, self._down = Wilder(self.period), Wilder(self.period)

    def update(self, close: float) -> float | None:
        if self._prev is None:
            self._prev = close
            return None
        ch, self._prev = close - self._prev, close
        u, d = self._up.update(max(ch, 0.0)), self._down.update(max(-ch, 0.0))
        if u is None or d is None:
            return None
        self.value = 100.0 if d == 0 else 100 - 100 / (1 + u / d)
        return self.value


@dataclass
class SessionVWAP:
    """VWAP anchored at a daily local reset time (typical-price weighted).

    Bars with no volume (CFD exports often have tick volume or none) are
    weighted equally, which turns it into a session TWAP of typical price.
    """

    tz: str = "Europe/London"
    reset: time = time(0, 0)
    value: float | None = field(default=None, init=False)
    _pv: float = field(default=0.0, init=False)
    _v: float = field(default=0.0, init=False)
    _session: date | None = field(default=None, init=False)

    def update(self, ts: datetime, high: float, low: float, close: float, volume: float = 0.0) -> float:
        local = ts.astimezone(ZoneInfo(self.tz))
        key = (local - timedelta(hours=self.reset.hour, minutes=self.reset.minute)).date()
        if key != self._session:
            self._session, self._pv, self._v = key, 0.0, 0.0
        w = volume if volume > 0 else 1.0
        self._pv += w * (high + low + close) / 3
        self._v += w
        self.value = self._pv / self._v
        return self.value


@dataclass
class HigherTimeframeEMA:
    """EMA of closes of *completed* higher-timeframe bars (e.g. 60-minute).

    A higher-timeframe bar only counts once a base bar from the next bucket
    arrives, so the value never includes an unfinished HTF bar. ``slope`` is
    the change of the EMA over the last completed HTF bar.
    """

    period: int = 50
    minutes: int = 60
    _ema: EMA = field(init=False)
    _bucket: datetime | None = field(default=None, init=False)
    _close: float | None = field(default=None, init=False)
    value: float | None = field(default=None, init=False)
    slope: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self._ema = EMA(self.period)

    def update(self, bar_start: datetime, close: float, base_minutes: int) -> float | None:
        # Bucket by the bar's *end* time so a base bar closing exactly on the
        # HTF boundary completes that HTF bar.
        end = bar_start + timedelta(minutes=base_minutes)
        epoch = end.replace(hour=0, minute=0, second=0, microsecond=0)
        width = timedelta(minutes=self.minutes)
        bucket = epoch + -((-(end - epoch)) // width) * width  # ceil to boundary
        if self._bucket is not None and bucket != self._bucket and self._close is not None:
            prev = self.value
            self.value = self._ema.update(self._close)
            if prev is not None and self.value is not None:
                self.slope = self.value - prev
        self._bucket, self._close = bucket, close
        if end == bucket:  # this base bar closes the HTF bar: it is complete now
            prev = self.value
            self.value = self._ema.update(close)
            if prev is not None and self.value is not None:
                self.slope = self.value - prev
            self._close = None
        return self.value
