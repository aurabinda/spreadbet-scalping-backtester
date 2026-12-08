"""Adapter from this cost model to the scaffold broker's ``CostModel`` protocol.

The scaffold's ``SimulatedBroker(cost_model=...)`` calls:

* ``fill_price(side, stake, bar) -> float``  (market fill at the bar's open)
* ``commission(side, stake, price) -> float``
* ``holding_cost(symbol, stake, price, start, end) -> float``  (positive = charge)

That covers spread, slippage and overnight funding. Stop/limit orders,
guaranteed stops and margin checks need :class:`SpreadBetAccount` (or the
broker growing equivalent hooks); this adapter alone does not apply them.

Bars are read duck-typed: ``timestamp`` (or ``time``/``datetime``/``date``),
``open/high/low/close`` and, when present, ``bid``/``ask`` (opening quote,
offsets held for the bar) or else ``bid_open`` ... ``ask_close``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .config import CostConfig
from .model import CostModel, OrderKind, QuoteBar, Side

_QUOTE_FIELDS = (
    "bid_open", "bid_high", "bid_low", "bid_close",
    "ask_open", "ask_high", "ask_low", "ask_close",
)


def to_quote_bar(bar: Any) -> QuoteBar:
    if isinstance(bar, QuoteBar):
        return bar
    ts = None
    for name in ("timestamp", "time", "datetime", "date"):
        ts = getattr(bar, name, None)
        if ts is not None:
            break
    if not isinstance(ts, datetime):
        raise TypeError("bar needs a datetime timestamp for session-dependent costs")
    bid, ask = getattr(bar, "bid", None), getattr(bar, "ask", None)
    if bid is not None and ask is not None:
        # Only the opening quote is known: hold its offsets from mid for the whole bar.
        down, up = bar.open - bid, ask - bar.open
        quotes = {
            "bid_open": bid, "bid_high": bar.high - down, "bid_low": bar.low - down, "bid_close": bar.close - down,
            "ask_open": ask, "ask_high": bar.high + up, "ask_low": bar.low + up, "ask_close": bar.close + up,
        }
    else:
        quotes = {f: getattr(bar, f, None) for f in _QUOTE_FIELDS}
    return QuoteBar(ts, bar.open, bar.high, bar.low, bar.close, **quotes)


def _side(side: Any) -> Side:
    if isinstance(side, Side):
        return side
    sign = getattr(side, "sign", None)
    if sign is None:
        sign = 1 if str(getattr(side, "value", side)).lower() in ("buy", "long") else -1
    return Side.BUY if sign > 0 else Side.SELL


class SpreadBetCostModel:
    """Implements the scaffold's cost protocol on top of :class:`CostModel`."""

    def __init__(self, config: CostConfig | None = None) -> None:
        self.model = CostModel(config)

    def fill_price(self, side: Any, stake: float, bar: Any) -> float:
        s = _side(side)
        qb = to_quote_bar(bar)
        q = self.model.dealing_quotes(qb, s)
        slip = self.model.slippage_points(qb, OrderKind.MARKET)
        return self.model.apply_slippage(q.open, s, slip)

    def commission(self, side: Any, stake: float, price: float) -> float:
        return 0.0  # spread bets carry no commission; the cost is in the spread

    def holding_cost(self, symbol: str, stake: float, price: float, start: datetime, end: datetime) -> float:
        if stake == 0:
            return 0.0
        side = Side.BUY if stake > 0 else Side.SELL
        days = self.model.rollover_days(start, end)
        return self.model.financing_cost(side, abs(stake), price, days)
