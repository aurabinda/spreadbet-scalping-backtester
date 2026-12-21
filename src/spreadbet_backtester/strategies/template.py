"""Template: copy this file to write a new strategy.

A strategy needs three things:

1. A frozen ``Params`` dataclass with every tunable setting (defaults = your rules).
2. A class built as ``Strategy(params)`` with ``on_bar(bar, account) -> list[Order]``.
   ``bar`` is the bar that just *closed*; orders you return are submitted
   after it, so the earliest fill is the next bar (no look-ahead).
   ``account`` is read-only for you: look at ``account.positions``,
   ``account.pending``, ``account.equity``; don't submit orders yourself.
3. A ``StrategySpec`` registered in ``strategies/__init__.py`` (name, classes,
   optimisation grid, per-symbol defaults).

Order types (``costmodel.Order``):

* market entry:  ``Order(Side.BUY, stake)``
* stop entry:    ``Order(Side.BUY, stake, OrderKind.STOP, price=level, expires_after_bars=1)``
* limit entry:   ``Order(Side.SELL, stake, OrderKind.LIMIT, price=level)``
* attach exits:  ``stop_loss=price`` / ``take_profit=price`` (or ``stop_distance`` /
  ``take_profit_distance`` in points from the fill)
* close:         ``Order(pos.side.opposite, pos.stake, close_position_id=pos.id)``

Stake is £ per point. Use :func:`risk_stake` to size from a % of capital.
Indicators that update bar by bar live in :mod:`spreadbet_backtester.indicators`.

This example: buy a break of the highest high of the last ``lookback`` bars
(sell a break of the lowest low), stop ``atr_stop_mult`` x ATR away, target
``risk_reward`` x risk, one position at a time.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from ..costmodel import Order, SpreadBetAccount
from ..costmodel.model import OrderKind, Side
from ..indicators import ATR
from ..models import Bar
from .registry import StrategySpec


def risk_stake(account: SpreadBetAccount, risk_pct: float, risk_points: float,
               capital: str = "equity") -> float:
    """Stake (£/pt) so that a stop-out ``risk_points`` away loses ``risk_pct`` of capital."""
    cash = account.equity if capital == "equity" else account.initial_cash
    return risk_pct * cash / risk_points if risk_points > 0 else 0.0


@dataclass(frozen=True)
class TemplateParams:
    lookback: int = 20
    atr_period: int = 14
    atr_stop_mult: float = 1.0
    risk_reward: float = 2.0
    risk_pct: float = 0.0025
    risk_capital: str = "equity"
    base_minutes: int = 5  # filled in by the tools from --tf; unused here


@dataclass
class TemplateStrategy:
    params: TemplateParams = field(default_factory=TemplateParams)

    def __post_init__(self) -> None:
        self._atr = ATR(self.params.atr_period)
        self._highs: deque[float] = deque(maxlen=self.params.lookback)
        self._lows: deque[float] = deque(maxlen=self.params.lookback)

    def on_bar(self, bar: Bar, account: SpreadBetAccount) -> list[Order]:
        p = self.params
        atr = self._atr.update(bar.high, bar.low, bar.close)
        self._highs.append(bar.high)
        self._lows.append(bar.low)
        if atr is None or len(self._highs) < p.lookback:
            return []
        if account.positions or account.pending:  # one position or order at a time
            return []

        risk = account.model.to_points(atr * p.atr_stop_mult)
        stake = risk_stake(account, p.risk_pct, risk, p.risk_capital)
        hi, lo = max(self._highs), min(self._lows)
        return [
            Order(Side.BUY, stake, OrderKind.STOP, price=hi, stop_distance=risk,
                  take_profit_distance=risk * p.risk_reward, expires_after_bars=1, tag="long"),
            Order(Side.SELL, stake, OrderKind.STOP, price=lo, stop_distance=risk,
                  take_profit_distance=risk * p.risk_reward, expires_after_bars=1, tag="short"),
        ]


# Registration: this spec is registered in strategies/__init__.py. A strategy in
# your own package can skip that and be loaded by path instead:
#   python examples/backtest.py --strategy my_package.my_module:SPEC ...
SPEC = StrategySpec(
    name="template",
    strategy=TemplateStrategy,
    params=TemplateParams,
    description="Copy-me example: N-bar high/low breakout with ATR stop",
    grid={"lookback": [10, 20, 40], "risk_reward": [1.5, 2.0]},
)
