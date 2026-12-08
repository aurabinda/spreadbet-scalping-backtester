"""Cost model hook used by the simulated broker and the engine.

Implement :class:`CostModel` to plug in spread, slippage, commission and
overnight financing rules. :class:`SimpleCostModel` is a minimal default.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from .models import Bar, Side


class CostModel(Protocol):
    def fill_price(self, side: Side, stake: float, bar: Bar) -> float:
        """Price paid (BUY) or received (SELL) for an order filled at ``bar``'s open."""
        ...

    def commission(self, side: Side, stake: float, price: float) -> float:
        """Explicit per-fill charge in account currency (0 for most spread bets)."""
        ...

    def holding_cost(
        self, symbol: str, stake: float, price: float, start: datetime, end: datetime
    ) -> float:
        """Cost of holding signed ``stake`` from ``start`` to ``end`` (e.g. overnight
        financing). Positive values reduce equity; negative values are credits."""
        ...


@dataclass(frozen=True)
class SimpleCostModel:
    """Fill at ask/bid (quoted or open +/- half spread) plus adverse slippage.

    spread_points: used only when a bar carries no bid/ask.
    slippage_points: extra adverse move on every fill.
    commission_per_fill: flat charge per fill.
    No financing: holding_cost is always zero.
    """

    spread_points: float = 0.0
    slippage_points: float = 0.0
    commission_per_fill: float = 0.0

    def fill_price(self, side: Side, stake: float, bar: Bar) -> float:
        if bar.bid is not None and bar.ask is not None:
            reference = bar.ask if side is Side.BUY else bar.bid
        else:
            reference = bar.open + side.sign * self.spread_points / 2
        return reference + side.sign * self.slippage_points

    def commission(self, side: Side, stake: float, price: float) -> float:
        return self.commission_per_fill

    def holding_cost(
        self, symbol: str, stake: float, price: float, start: datetime, end: datetime
    ) -> float:
        return 0.0
