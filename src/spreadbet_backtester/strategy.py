from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Protocol

from .models import Bar, SignalEvent


class Strategy(Protocol):
    """A strategy sees each bar once it has closed and returns a target stake.

    Whatever it returns is executed on the *next* bar's open by the engine.
    """

    def on_bar(self, bar: Bar) -> SignalEvent | None: ...


def _mean(values) -> float:
    return sum(values) / len(values)


def _rsi(closes: list[float], period: int) -> float | None:
    if len(closes) <= period:
        return None
    changes = [closes[i] - closes[i - 1] for i in range(len(closes) - period, len(closes))]
    avg_gain = sum(max(c, 0.0) for c in changes) / period
    avg_loss = sum(max(-c, 0.0) for c in changes) / period
    if avg_loss == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


@dataclass
class MovingAverageCrossStrategy:
    """Fast/slow moving-average crossover. Long above, short (or flat) below."""

    fast_window: int = 3
    slow_window: int = 5
    stake: float = 1.0
    allow_short: bool = True
    _closes: deque[float] = field(default_factory=deque, init=False)
    _target: float | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if not 0 < self.fast_window < self.slow_window:
            raise ValueError("fast_window must be smaller than slow_window")

    def on_bar(self, bar: Bar) -> SignalEvent | None:
        self._closes.append(bar.close)
        if len(self._closes) > self.slow_window:
            self._closes.popleft()
        if len(self._closes) < self.slow_window:
            return None
        closes = list(self._closes)
        fast, slow = _mean(closes[-self.fast_window :]), _mean(closes)
        if fast > slow:
            target = self.stake
        elif fast < slow:
            target = -self.stake if self.allow_short else 0.0
        else:
            return None
        if target == self._target:
            return None
        self._target = target
        return SignalEvent(bar.timestamp, bar.symbol, target)


@dataclass
class RSIMeanReversionStrategy:
    """RSI mean reversion with point-based take-profit and stop-loss.

    Long when RSI <= oversold, short when RSI >= overbought (if allowed).
    Exits on RSI crossing back through 50, or on TP/SL measured on the close
    against the signal-bar close. Exits execute on the next bar's open.
    """

    period: int = 14
    oversold: float = 30.0
    overbought: float = 70.0
    take_profit_points: float = 10.0
    stop_loss_points: float = 5.0
    stake: float = 1.0
    allow_short: bool = True
    _closes: list[float] = field(default_factory=list, init=False)
    _direction: int = field(default=0, init=False)
    _reference: float = field(default=0.0, init=False)

    def on_bar(self, bar: Bar) -> SignalEvent | None:
        self._closes.append(bar.close)
        if len(self._closes) > self.period + 1:
            self._closes.pop(0)
        rsi = _rsi(self._closes, self.period)
        if rsi is None:
            return None

        if self._direction == 0:
            if rsi <= self.oversold:
                direction = 1
            elif rsi >= self.overbought and self.allow_short:
                direction = -1
            else:
                return None
            self._direction, self._reference = direction, bar.close
            return SignalEvent(bar.timestamp, bar.symbol, direction * self.stake)

        move = self._direction * (bar.close - self._reference)
        rsi_exit = rsi >= 50 if self._direction > 0 else rsi <= 50
        if rsi_exit or move >= self.take_profit_points or move <= -self.stop_loss_points:
            self._direction = 0
            return SignalEvent(bar.timestamp, bar.symbol, 0.0)
        return None
