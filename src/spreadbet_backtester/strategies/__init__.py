"""Order-based strategies for :func:`spreadbet_backtester.run_spreadbet_backtest`.

Every strategy here is registered by name (see :mod:`.registry`) so the
command line tools can backtest and optimise it:

    python examples/backtest.py --strategy ema_pullback --data US30=... --tf 5
    python examples/optimise.py --strategy opening_range --data US30=...

To add your own, copy ``template.py``, then register it at the bottom of
this file (or pass ``--strategy my_package.my_module:SPEC``).
"""

from .ema_pullback import EmaPullbackParams, EmaPullbackStrategy
from .opening_range import OpeningRangeParams, OpeningRangeStrategy
from .registry import (
    REGISTRY,
    StrategySpec,
    build_strategy,
    expand_grid,
    get_strategy,
    parse_value,
    register,
)
from .template import SPEC as TEMPLATE_SPEC
from .template import TemplateParams, TemplateStrategy
from .vwap_reversion import VwapReversionParams, VwapReversionStrategy

# Entry windows, UK time: European open and US cash open + 3 hours.
EU = ("07:00", "11:00")
US = ("14:30", "17:30")

# Round-trip cost estimates (spread + two stop slippages), points. Used only by
# the cost-to-risk filter; the backtest itself charges the full cost model.
_COST = {"US30": 3.3, "NAS100": 1.8, "GER40": 1.8}

register(StrategySpec(
    name="ema_pullback",
    strategy=EmaPullbackStrategy,
    params=EmaPullbackParams,
    description="Aura's 20 EMA cross + pullback candle, stop entry at its high/low",
    grid={
        "entry_sessions": [
            {"label": "all", "entry_sessions": None},
            {"label": "eu", "entry_sessions": (EU,)},
            {"label": "us", "entry_sessions": (US,)},
            {"label": "eu+us", "entry_sessions": (EU, US)},
        ],
        "htf_minutes": [None, 60],
        "adx_min": [None, 20.0],
        "stop": [
            {"label": "pullback", "stop_mode": "pullback"},
            {"label": "atr1.0", "stop_mode": "atr", "atr_stop_mult": 1.0},
            {"label": "atr1.5", "stop_mode": "atr", "atr_stop_mult": 1.5},
        ],
        "risk_reward": [1.5, 2.0, 3.0],
        "vwap_filter": [False, True],
        "max_cost_to_risk": [None, 0.25],
    },
    per_symbol={
        "US30": {"flat_time": "20:55", "cost_estimate_points": _COST["US30"]},
        "NAS100": {"flat_time": "20:55", "cost_estimate_points": _COST["NAS100"]},
        "GER40": {"flat_time": "16:25", "cost_estimate_points": _COST["GER40"]},
    },
))

register(StrategySpec(
    name="opening_range",
    strategy=OpeningRangeStrategy,
    params=OpeningRangeParams,
    description="Opening range breakout at the cash open, one trade a day",
    grid={
        "range_minutes": [15, 30],
        "stop": [
            {"label": "range", "stop_mode": "range"},
            {"label": "mid", "stop_mode": "mid"},
        ],
        "risk_reward": [1.0, 1.5, 2.0, 3.0],
        "htf_minutes": [None, 60],
        "max_range_atr": [None, 4.0],
    },
    per_symbol={
        "US30": {"session_open": "14:30", "entry_until": "16:30", "flat_time": "20:55",
                 "cost_estimate_points": _COST["US30"]},
        "NAS100": {"session_open": "14:30", "entry_until": "16:30", "flat_time": "20:55",
                   "cost_estimate_points": _COST["NAS100"]},
        "GER40": {"session_open": "08:00", "entry_until": "10:00", "flat_time": "16:25",
                  "cost_estimate_points": _COST["GER40"]},
    },
))

register(StrategySpec(
    name="vwap_reversion",
    strategy=VwapReversionStrategy,
    params=VwapReversionParams,
    description="Fade stretches beyond k x ATR from the session VWAP, target VWAP",
    grid={
        "band_atr": [1.5, 2.0, 2.5, 3.0],
        "stop_atr": [1.0, 1.5, 2.0],
        "adx_max": [None, 25.0],
        "rsi": [
            {"label": "off", "rsi_high": None, "rsi_low": None},
            {"label": "70/30", "rsi_high": 70.0, "rsi_low": 30.0},
        ],
        "entry_sessions": [
            {"label": "all", "entry_sessions": None},
            {"label": "eu+us", "entry_sessions": (EU, US)},
        ],
        "max_hold_bars": [None, 12],
    },
    per_symbol={
        "US30": {"flat_time": "20:55", "vwap_reset": "14:30", "cost_estimate_points": _COST["US30"]},
        "NAS100": {"flat_time": "20:55", "vwap_reset": "14:30", "cost_estimate_points": _COST["NAS100"]},
        "GER40": {"flat_time": "16:25", "vwap_reset": "08:00", "cost_estimate_points": _COST["GER40"]},
    },
))

register(TEMPLATE_SPEC)

__all__ = [
    "REGISTRY",
    "EmaPullbackParams",
    "EmaPullbackStrategy",
    "OpeningRangeParams",
    "OpeningRangeStrategy",
    "StrategySpec",
    "TemplateParams",
    "TemplateStrategy",
    "VwapReversionParams",
    "VwapReversionStrategy",
    "build_strategy",
    "expand_grid",
    "get_strategy",
    "parse_value",
    "register",
]
