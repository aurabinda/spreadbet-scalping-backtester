"""Shared plumbing for the command line tools: data loading and cost set-up.

Kept separate from the examples so notebooks can use the same steps:

    from spreadbet_backtester.workflow import load_minute_bars, costs_for
    bars_1m = load_minute_bars("US30_SB_M1.csv", "US30")
    cfg = costs_for("US30", timeframe=5)
"""

from __future__ import annotations

import math
from dataclasses import replace
from pathlib import Path

from .costmodel import CostConfig
from .models import Bar

ROOT = Path(__file__).resolve().parents[2]

# Cost configs per symbol (Pepperstone UK spread bets). Add a symbol here and
# a TOML in examples/ to support a new market.
COST_FILES = {
    "US30": "examples/costs_us30.toml",
    "NAS100": "examples/costs_nas100.toml",
    "GER40": "examples/costs_ger40.toml",
    "XAUUSD": "examples/costs_xauusd.toml",
    "UK100": "examples/costs_uk100.toml",
}


def symbol_from_path(path: str) -> str:
    """'US30_SB_M1_2026....csv' -> 'US30'."""
    stem = Path(path).name.upper()
    for sym in sorted(COST_FILES, key=len, reverse=True):
        if sym in stem:
            return sym
    raise ValueError(f"can't tell the symbol from {path!r}; use SYMBOL=path")


def load_minute_bars(path: str, symbol: str, fmt: str = "mt5",
                     mt5_point: float = 0.1, start: str | None = None,
                     end: str | None = None) -> list[Bar]:
    """Load 1-minute bars as engine :class:`Bar` objects (mid OHLC + quote at open).

    ``fmt="mt5"``: MetaTrader 5 Symbols > Bars export (bid prices, server time
    NY+7, spread column in points of ``mt5_point``, 0.1 for Pepperstone indices).
    ``fmt="generic"``: ``timestamp,bid_open,...,ask_close,volume`` in UTC.
    """
    from .data import GENERIC_BARS, MT5_BARS, frame_to_bars, read_bar_frame

    if fmt == "mt5":
        frame = read_bar_frame(path, replace(MT5_BARS, spread_multiplier=mt5_point),
                               price_side="bid", start=start, end=end)
    elif fmt == "generic":
        frame = read_bar_frame(path, GENERIC_BARS, start=start, end=end)
    else:
        raise ValueError(f"unknown format {fmt!r}")
    return [b.to_bar() for b in frame_to_bars(frame, symbol)]


def costs_for(symbol: str, timeframe: int = 1, quoted_spread: bool = True,
              path: str | None = None) -> CostConfig:
    """Cost config for ``symbol`` adjusted to the bar length.

    * ``quoted_spread``: use the spread recorded in the data (never below the
      config's ``min_points``) instead of the config's fixed spread.
    * The volatility part of slippage (``vol_coefficient x bar range``) was
      calibrated on 1-minute bars. A 15-minute bar's range is ~sqrt(15) times
      larger without fills being any worse, so the coefficient is divided by
      sqrt(timeframe) to keep slippage per fill comparable across timeframes.
    """
    cfg = CostConfig.from_toml(str(ROOT / (path or COST_FILES[symbol.upper()])))
    if quoted_spread:
        cfg = replace(cfg, spread=replace(cfg.spread, mode="quoted"))
    if timeframe > 1:
        cfg = replace(cfg, slippage=replace(
            cfg.slippage, vol_coefficient=cfg.slippage.vol_coefficient / math.sqrt(timeframe)))
    return cfg
