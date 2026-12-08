"""Order types and OHLC fill rules for market, limit, stop and guaranteed stop orders.

Fill rules (``side`` is the side of the *order*; buys deal on the ask,
sells on the bid):

* Market: fills at the bar's open, plus slippage.
* Limit: triggers when the bar trades through the limit. Fills at the limit,
  or at the open if the bar gaps through it (price improvement). No slippage.
* Stop: triggers when the bar trades through the stop. Fills at the stop or
  at the open if the bar gaps through it (gap risk), plus stop slippage.
* Guaranteed stop: triggers like a stop but always fills exactly at the
  stop level, gap or not. The GSL premium is charged separately.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import CostModel, OrderKind, QuoteBar, Side


@dataclass(frozen=True)
class FillResult:
    price: float
    slippage_points: float


def _triggered(kind: OrderKind, side: Side, level: float, high: float, low: float) -> bool:
    # A buy limit / sell stop wants price to fall to the level; the others rise.
    wants_lower = (kind is OrderKind.LIMIT) == (side is Side.BUY)
    return low <= level if wants_lower else high >= level


def try_fill(
    model: CostModel,
    bar: QuoteBar,
    side: Side,
    kind: OrderKind,
    level: float | None = None,
) -> FillResult | None:
    """Return the fill for an order resting during ``bar``, or None if not hit."""
    q = model.dealing_quotes(bar, side)
    if kind is OrderKind.MARKET:
        slip = model.slippage_points(bar, kind)
        return FillResult(model.apply_slippage(q.open, side, slip), slip)

    if level is None:
        raise ValueError(f"{kind.value} order needs a price level")
    if not _triggered(kind, side, level, q.high, q.low):
        return None

    if kind is OrderKind.LIMIT:
        # Better of limit and open: buys want lower, sells want higher.
        price = min(level, q.open) if side is Side.BUY else max(level, q.open)
        return FillResult(price, 0.0)

    if kind is OrderKind.GUARANTEED_STOP:
        return FillResult(level, 0.0)

    # Normal stop: worse of stop and open (gap), then slippage.
    base = max(level, q.open) if side is Side.BUY else min(level, q.open)
    slip = model.slippage_points(bar, kind)
    return FillResult(model.apply_slippage(base, side, slip), slip)


def gapped_through(model: CostModel, bar: QuoteBar, side: Side, kind: OrderKind, level: float) -> bool:
    """True if the open is already beyond the level (the order fills at the open)."""
    q = model.dealing_quotes(bar, side)
    return _triggered(kind, side, level, q.open, q.open)
