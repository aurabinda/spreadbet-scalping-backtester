"""Domain events for an intraday, spread bet oriented backtest.

Prices are in *points* (the instrument's quoted price). Quantities are
*stakes* in account currency per point, so P&L = stake * price change.
Positive stake = long, negative stake = short.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class Side(StrEnum):
    BUY = "BUY"
    SELL = "SELL"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1


@dataclass(frozen=True)
class Bar:
    """One intraday OHLC bar of mid prices, with an optional quote at the bar open.

    ``bid`` / ``ask`` are the quote available when the bar opens, which is
    when orders queued from the previous bar are filled. When they are
    missing, the cost model derives them from ``open`` and its spread.
    """

    timestamp: datetime
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    bid: float | None = None
    ask: float | None = None

    def __post_init__(self) -> None:
        if (self.bid is None) != (self.ask is None):
            raise ValueError("bid and ask must be given together")
        if self.bid is not None and self.ask is not None and self.bid > self.ask:
            raise ValueError("bid must not exceed ask")

    @property
    def spread(self) -> float | None:
        if self.bid is None or self.ask is None:
            return None
        return self.ask - self.bid


@dataclass(frozen=True)
class SignalEvent:
    """A strategy's desired position (signed stake per point) after this bar."""

    timestamp: datetime
    symbol: str
    target_stake: float


@dataclass(frozen=True)
class OrderEvent:
    timestamp: datetime  # bar whose close produced the signal
    symbol: str
    side: Side
    stake: float


@dataclass(frozen=True)
class FillEvent:
    timestamp: datetime  # bar on whose open the order was filled
    symbol: str
    side: Side
    stake: float
    price: float
    commission: float
    order_timestamp: datetime | None = None


@dataclass(frozen=True)
class TradeRecord:
    """A closed round trip (or the closed part of one)."""

    symbol: str
    direction: int  # +1 long, -1 short
    entry_timestamp: datetime
    exit_timestamp: datetime
    stake: float
    entry_price: float
    exit_price: float
    entry_commission: float
    exit_commission: float

    @property
    def points(self) -> float:
        return self.direction * (self.exit_price - self.entry_price)

    @property
    def gross_profit(self) -> float:
        return self.points * self.stake

    @property
    def net_profit(self) -> float:
        return self.gross_profit - self.entry_commission - self.exit_commission

    @property
    def holding_time(self):
        return self.exit_timestamp - self.entry_timestamp
