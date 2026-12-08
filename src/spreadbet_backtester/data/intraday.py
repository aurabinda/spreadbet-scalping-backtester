"""Intraday market data records with separate bid and ask prices.

Spread bets are quoted two-way, so a scalping backtest has to buy at the ask
and sell at the bid. These records keep both sides instead of a single mid
price, so the spread cost falls out of the data rather than a flat guess.

All timestamps are timezone-aware UTC ``datetime`` objects. A bar's
timestamp is the bar's *open* time (the usual convention for Dukascopy,
HistData and most broker exports): the bar covers ``[timestamp, timestamp + period)``
and its close is only known at ``timestamp + period``. The engine must not
act on a bar's close before that moment.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class BidAskBar:
    """One OHLC bar with bid and ask prices."""

    timestamp: datetime
    symbol: str
    bid_open: float
    bid_high: float
    bid_low: float
    bid_close: float
    ask_open: float
    ask_high: float
    ask_low: float
    ask_close: float
    volume: float = 0.0

    @property
    def mid_open(self) -> float:
        return (self.bid_open + self.ask_open) / 2

    @property
    def mid_high(self) -> float:
        return (self.bid_high + self.ask_high) / 2

    @property
    def mid_low(self) -> float:
        return (self.bid_low + self.ask_low) / 2

    @property
    def mid_close(self) -> float:
        return (self.bid_close + self.ask_close) / 2

    @property
    def spread_open(self) -> float:
        return self.ask_open - self.bid_open

    @property
    def spread(self) -> float:
        """Spread at the close of the bar, in price units."""
        return self.ask_close - self.bid_close

    # Convenience aliases so mid-based strategy code can read a BidAskBar
    # like a plain OHLC bar.
    @property
    def open(self) -> float:
        return self.mid_open

    @property
    def high(self) -> float:
        return self.mid_high

    @property
    def low(self) -> float:
        return self.mid_low

    @property
    def close(self) -> float:
        return self.mid_close

    def to_bar(self):
        """Convert to the engine's ``models.Bar``: mid OHLC, with the bid/ask quote
        at the bar open (where next-bar fills happen)."""
        from ..models import Bar  # provided by the core scaffold

        return Bar(
            timestamp=self.timestamp,
            symbol=self.symbol,
            open=self.mid_open,
            high=self.mid_high,
            low=self.mid_low,
            close=self.mid_close,
            volume=self.volume,
            bid=self.bid_open,
            ask=self.ask_open,
        )


@dataclass(frozen=True, slots=True)
class QuoteTick:
    """One top-of-book quote update."""

    timestamp: datetime
    symbol: str
    bid: float
    ask: float
    bid_size: float | None = None
    ask_size: float | None = None

    @property
    def mid(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def spread(self) -> float:
        return self.ask - self.bid
