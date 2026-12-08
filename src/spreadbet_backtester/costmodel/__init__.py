"""Spread bet cost model: spread, slippage, overnight funding, guaranteed stops, margin.

Self-contained: depends only on the standard library, so it can be dropped
into any bar-by-bar engine. See ``account.SpreadBetAccount`` for the
integration point.
"""

from .account import Fill, LedgerEntry, Order, OrderStatus, Position, SpreadBetAccount
from .adapter import SpreadBetCostModel, to_quote_bar
from .config import (
    CostConfig,
    FillConfig,
    FinancingConfig,
    GuaranteedStopConfig,
    InstrumentConfig,
    MarginConfig,
    SessionWindow,
    SlippageConfig,
    SpreadConfig,
)
from .model import CostModel, OrderKind, QuoteBar, Side
from .orders import FillResult, try_fill

__all__ = [
    "CostConfig",
    "CostModel",
    "Fill",
    "FillConfig",
    "FillResult",
    "FinancingConfig",
    "GuaranteedStopConfig",
    "InstrumentConfig",
    "LedgerEntry",
    "MarginConfig",
    "Order",
    "OrderKind",
    "OrderStatus",
    "Position",
    "QuoteBar",
    "SessionWindow",
    "Side",
    "SlippageConfig",
    "SpreadBetAccount",
    "SpreadBetCostModel",
    "SpreadConfig",
    "to_quote_bar",
    "try_fill",
]
