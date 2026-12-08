"""Tweakable parameters for the spread bet cost model.

Every number a broker charges you lives here, so a backtest can be re-run
with different assumptions without touching code. Defaults are loosely
modelled on a UK retail spread betting account trading the FTSE 100 daily
funded bet. Values marked ``GUESS`` are placeholders that should be checked
against your own broker's product details before trusting any result.

All prices and distances are in *points* unless a name says otherwise.
A stake is in pounds per point (fractional stakes such as 0.5 are allowed).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, is_dataclass
from datetime import time
from typing import Any


@dataclass(frozen=True)
class SessionWindow:
    """A named intraday window in the instrument's local time zone.

    ``start`` is inclusive, ``end`` exclusive. A window may wrap midnight
    (for example 21:00 to 01:00).
    """

    name: str
    start: time
    end: time

    def contains(self, t: time) -> bool:
        if self.start <= self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end


# GUESS: rough FTSE cash session split, London time.
DEFAULT_SESSIONS: tuple[SessionWindow, ...] = (
    SessionWindow("pre_open", time(0, 0), time(8, 0)),
    SessionWindow("open", time(8, 0), time(8, 30)),
    SessionWindow("london", time(8, 30), time(14, 30)),
    SessionWindow("us_overlap", time(14, 30), time(16, 30)),
    SessionWindow("post_close", time(16, 30), time(21, 0)),
    SessionWindow("rollover", time(21, 0), time(0, 0)),
)


@dataclass(frozen=True)
class InstrumentConfig:
    """What is being traded and how its price maps to points."""

    symbol: str = "UK100"
    # Price units per point. 1.0 for indices quoted in points,
    # 0.0001 for a major FX pair quoted as 1.0850.
    point_size: float = 1.0
    timezone: str = "Europe/London"
    sessions: tuple[SessionWindow, ...] = DEFAULT_SESSIONS
    min_stake: float = 0.5  # GUESS: £/point
    stake_step: float = 0.01  # GUESS: stakes are rounded down to this step


@dataclass(frozen=True)
class SpreadConfig:
    """How the dealing spread is applied to fills.

    ``mode="quoted"`` uses the bar's own bid/ask (when the data has it) and
    adds ``markup_points`` on top. ``mode="fixed"`` ignores quotes and builds
    bid/ask from the mid using ``fixed_points`` or a per-session override.
    In both modes the spread is never narrower than ``min_points``.
    """

    mode: str = "fixed"  # "fixed" | "quoted"
    fixed_points: float = 1.0  # GUESS: FTSE in-hours dealing spread
    session_points: Mapping[str, float] = field(
        default_factory=lambda: {
            "pre_open": 4.0,  # GUESS: out-of-hours spread
            "post_close": 2.0,  # GUESS
            "rollover": 4.0,  # GUESS
        }
    )
    markup_points: float = 0.0
    min_points: float = 0.0

    def __post_init__(self) -> None:
        if self.mode not in ("fixed", "quoted"):
            raise ValueError(f"spread mode must be 'fixed' or 'quoted', got {self.mode!r}")


@dataclass(frozen=True)
class SlippageConfig:
    """Adverse price movement on top of the spread, in points.

    slippage = (base_points * session_multiplier + vol_coefficient * bar_range)
               * order_type_multiplier

    ``bar_range`` is the high-low range of the fill bar in points, so slippage
    widens when the market is moving fast. Limit orders and guaranteed stops
    never slip.
    """

    base_points: float = 0.2  # GUESS
    session_multipliers: Mapping[str, float] = field(
        default_factory=lambda: {
            "pre_open": 2.0,  # GUESS
            "open": 2.5,  # GUESS: the opening auction is the worst time to scalp
            "london": 1.0,
            "us_overlap": 1.5,  # GUESS: US data releases
            "post_close": 1.5,  # GUESS
            "rollover": 3.0,  # GUESS
        }
    )
    vol_coefficient: float = 0.05  # GUESS: points of slippage per point of bar range
    market_multiplier: float = 1.0
    stop_multiplier: float = 1.5  # GUESS: stops fill into momentum
    max_points: float | None = None


@dataclass(frozen=True)
class FinancingConfig:
    """Overnight funding for a daily funded bet (DFB).

    Charged on the notional (stake * price in points) for every position open
    through the rollover time. Longs pay ``benchmark + admin_fee``; shorts
    receive ``benchmark - admin_fee`` (which becomes a charge when the fee is
    larger than the benchmark rate).
    """

    benchmark_rate: float = 0.0375  # GUESS: SONIA/base rate, update to the backtest period
    admin_fee: float = 0.025  # GUESS: typical UK broker index admin fee (2.5% a year)
    day_count: int = 365
    rollover_time: time = time(22, 0)  # GUESS: 10pm UK
    # The rollover on this weekday is charged ``weekend_multiplier`` days
    # (0=Monday ... 4=Friday). Use None for no weekend uplift.
    weekend_weekday: int | None = 4  # GUESS: indices charge the weekend on Friday
    weekend_multiplier: int = 3
    # Rollovers on these weekdays are not charged (the weekend is billed above).
    no_rollover_weekdays: tuple[int, ...] = (5, 6)
    # Optional fixed overrides for the yearly rate, e.g. broker quoted rates.
    long_rate_override: float | None = None
    short_rate_override: float | None = None

    def long_rate(self) -> float:
        if self.long_rate_override is not None:
            return self.long_rate_override
        return self.benchmark_rate + self.admin_fee

    def short_rate(self) -> float:
        """Yearly rate *received* by a short; negative means the short pays."""
        if self.short_rate_override is not None:
            return self.short_rate_override
        return self.benchmark_rate - self.admin_fee


@dataclass(frozen=True)
class GuaranteedStopConfig:
    """Guaranteed stop loss (GSL) terms."""

    premium_points: float = 3.0  # GUESS: check the broker's market info sheet
    # True: premium is only charged if the GSL is triggered (IG style).
    # False: premium is charged when the GSL is attached.
    charge_on_trigger_only: bool = True
    min_distance_points: float = 20.0  # GUESS: minimum GSL distance from price


@dataclass(frozen=True)
class MarginConfig:
    """Retail margin rules.

    ``margin_factor`` of 0.05 is the 20:1 retail cap on major indices.
    A position is refused if the margin it needs exceeds available funds.
    All positions are closed out when equity falls to
    ``close_out_level`` of margin in use (the 50% retail rule).
    """

    margin_factor: float = 0.05
    close_out_level: float = 0.5
    # Extra margin per point of GSL-protected risk is not modelled; brokers
    # often cap margin at stop distance * stake + premium for GSL trades.
    gsl_caps_margin: bool = True


@dataclass(frozen=True)
class FillConfig:
    """How intrabar order fills are resolved on OHLC data."""

    # When a bar touches both the stop and the take-profit of a position we
    # cannot know which came first. "stop_first" is the conservative default.
    same_bar_priority: str = "stop_first"  # "stop_first" | "limit_first"

    def __post_init__(self) -> None:
        if self.same_bar_priority not in ("stop_first", "limit_first"):
            raise ValueError("same_bar_priority must be 'stop_first' or 'limit_first'")


@dataclass(frozen=True)
class CostConfig:
    """All cost and execution parameters for one instrument."""

    instrument: InstrumentConfig = field(default_factory=InstrumentConfig)
    spread: SpreadConfig = field(default_factory=SpreadConfig)
    slippage: SlippageConfig = field(default_factory=SlippageConfig)
    financing: FinancingConfig = field(default_factory=FinancingConfig)
    guaranteed_stop: GuaranteedStopConfig = field(default_factory=GuaranteedStopConfig)
    margin: MarginConfig = field(default_factory=MarginConfig)
    fills: FillConfig = field(default_factory=FillConfig)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CostConfig:
        """Build from a nested dict, e.g. a parsed TOML file.

        Missing keys keep their defaults. Times may be given as "HH:MM".
        Sessions are a list of ``{name, start, end}`` tables.
        """
        return _build(cls, data)

    @classmethod
    def from_toml(cls, path: str) -> CostConfig:
        import tomllib

        with open(path, "rb") as fh:
            return cls.from_dict(tomllib.load(fh))


def _parse_time(value: Any) -> time:
    if isinstance(value, time):
        return value
    hh, mm = str(value).split(":")[:2]
    return time(int(hh), int(mm))


def _build(cls: type, data: Mapping[str, Any]) -> Any:
    kwargs: dict[str, Any] = {}
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ValueError(f"unknown {cls.__name__} keys: {sorted(unknown)}")
    defaults = cls()
    for name, value in data.items():
        current = getattr(defaults, name)
        if is_dataclass(current) and isinstance(value, Mapping):
            kwargs[name] = _build(type(current), value)
        elif name == "sessions":
            kwargs[name] = tuple(
                SessionWindow(s["name"], _parse_time(s["start"]), _parse_time(s["end"]))
                for s in value
            )
        elif isinstance(current, time):
            kwargs[name] = _parse_time(value)
        elif isinstance(value, list):
            kwargs[name] = tuple(value)
        else:
            kwargs[name] = value
    return cls(**kwargs)
