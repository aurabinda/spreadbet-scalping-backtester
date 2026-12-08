"""20 EMA cross-and-pullback scalp on 5-minute bars (Aura's rules).

BUY
1. A green candle crosses the EMA and closes above it (the *cross* candle).
2. Within the next ``confirm_window`` candles, look for a red candle that
   closes above the EMA (the *pullback* candle). If any candle in that window
   closes below the EMA, the setup is cancelled.
3. Entry: buy stop at the pullback candle's high, working on the next candle.

SELL is the mirror: a red candle crosses and closes below the EMA, a green
candle within the window closes below it, sell stop at that candle's low.

Risk: stop at the pullback candle's opposite extreme (plus a buffer), take
profit at ``risk_reward`` x the stop distance, stake sized so a stop-out
loses ``risk_pct`` of capital.

Decisions are made on each bar's close using the EMA including that close,
as a chart shows it. Orders are submitted after the bar closes, so the
earliest fill is the next bar. Parameters marked GUESS were not specified.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..costmodel import Order, SpreadBetAccount
from ..costmodel.account import OrderStatus
from ..costmodel.model import OrderKind, Side
from ..models import Bar


@dataclass(frozen=True)
class EmaPullbackParams:
    ema_period: int = 20
    # Candles after the cross candle in which the pullback must appear.
    confirm_window: int = 2
    # How a candle "crosses" the EMA:
    #   "body": opens on one side and closes on the other   (GUESS: default)
    #   "wick": any part of the candle touches the EMA, close on the new side
    #   "close": previous close on the other side of the EMA
    cross_mode: str = "body"
    # Bars the entry stop order stays working before it expires.
    entry_expiry_bars: int = 1
    entry_buffer_points: float = 0.0  # GUESS: added beyond the pullback high/low
    # Stop placement:
    #   "pullback": beyond the pullback candle's low (long) / high (short) (GUESS: default)
    #   "setup":    beyond the extreme of the cross candle through the pullback candle
    #   "points":   fixed ``stop_points`` from the entry level
    stop_mode: str = "pullback"
    stop_buffer_points: float = 0.5  # GUESS
    stop_points: float = 10.0  # used only with stop_mode="points"
    min_stop_points: float = 2.0  # GUESS: skip setups with a stop tighter than this
    max_stop_points: float | None = None  # skip setups with a wider stop
    risk_reward: float | None = 3.0  # take profit = 3R (Aura); None = no target
    # Sizing: stake (£/pt) = risk_pct x capital / stop distance in points.
    risk_pct: float = 0.0025  # 0.25% of capital per trade (Aura)
    risk_capital: str = "equity"  # "equity" (compounding) or "initial"
    fixed_stake: float | None = None  # set to override risk sizing
    guaranteed_stop: bool = False
    allow_long: bool = True
    allow_short: bool = True

    def __post_init__(self) -> None:
        if self.ema_period < 1 or self.confirm_window < 1 or self.entry_expiry_bars < 1:
            raise ValueError("ema_period, confirm_window and entry_expiry_bars must be >= 1")
        if self.cross_mode not in ("body", "wick", "close"):
            raise ValueError("cross_mode must be body, wick or close")
        if self.stop_mode not in ("pullback", "setup", "points"):
            raise ValueError("stop_mode must be pullback, setup or points")
        if self.risk_capital not in ("equity", "initial"):
            raise ValueError("risk_capital must be equity or initial")


@dataclass
class _Setup:
    direction: int  # +1 long, -1 short
    bars_left: int
    extreme: float  # lowest low (long) / highest high (short) since the cross candle


@dataclass
class EmaPullbackStrategy:
    params: EmaPullbackParams = field(default_factory=EmaPullbackParams)
    ema: float | None = field(default=None, init=False)
    _seed: list[float] = field(default_factory=list, init=False)
    _prev: Bar | None = field(default=None, init=False)
    _prev_ema: float | None = field(default=None, init=False)
    _setup: _Setup | None = field(default=None, init=False)
    _working: Order | None = field(default=None, init=False)
    # Diagnostics: how many setups reached each stage.
    stats: dict[str, int] = field(
        default_factory=lambda: {"crosses": 0, "cancelled": 0, "timed_out": 0,
                                 "triggers": 0, "skipped_stop": 0, "skipped_busy": 0},
        init=False,
    )

    # ------------------------------------------------------------------ EMA
    def _update_ema(self, close: float) -> float | None:
        n = self.params.ema_period
        if self.ema is None:
            self._seed.append(close)
            if len(self._seed) == n:  # seed with the SMA of the first n closes
                self.ema = sum(self._seed) / n
            return self.ema
        alpha = 2.0 / (n + 1)
        self.ema = alpha * close + (1 - alpha) * self.ema
        return self.ema

    def _crossed(self, bar: Bar, ema: float, direction: int) -> bool:
        mode = self.params.cross_mode
        if direction > 0:
            if not (bar.close > bar.open and bar.close > ema):
                return False
            if mode == "body":
                return bar.open < ema
            if mode == "wick":
                return bar.low <= ema
            return self._prev is not None and self._prev_ema is not None and self._prev.close <= self._prev_ema
        if not (bar.close < bar.open and bar.close < ema):
            return False
        if mode == "body":
            return bar.open > ema
        if mode == "wick":
            return bar.high >= ema
        return self._prev is not None and self._prev_ema is not None and self._prev.close >= self._prev_ema

    # ------------------------------------------------------------- per bar
    def on_bar(self, bar: Bar, account: SpreadBetAccount) -> list[Order]:
        prev_ema = self.ema
        ema = self._update_ema(bar.close)
        orders: list[Order] = []
        if ema is not None and prev_ema is not None:
            self._prev_ema = prev_ema
            orders = self._step(bar, ema, account)
        self._prev, self._prev_ema = bar, ema
        return orders

    def _step(self, bar: Bar, ema: float, account: SpreadBetAccount) -> list[Order]:
        orders: list[Order] = []
        s = self._setup
        if s is not None:
            s.extreme = min(s.extreme, bar.low) if s.direction > 0 else max(s.extreme, bar.high)
            closed_wrong_side = bar.close < ema if s.direction > 0 else bar.close > ema
            is_pullback = (bar.close < bar.open and bar.close > ema) if s.direction > 0 \
                else (bar.close > bar.open and bar.close < ema)
            if closed_wrong_side:
                self.stats["cancelled"] += 1
                self._setup = None
            elif is_pullback:
                self.stats["triggers"] += 1
                self._setup = None
                order = self._entry_order(bar, s, account)
                if order is not None:
                    orders.append(order)
            else:
                s.bars_left -= 1
                if s.bars_left == 0:
                    self.stats["timed_out"] += 1
                    self._setup = None

        # A new cross starts (or replaces) a setup. Checked after the old setup,
        # so a bearish cross that cancels a long setup can start a short one.
        if self._setup is None and not orders:
            for direction, allowed in ((1, self.params.allow_long), (-1, self.params.allow_short)):
                if allowed and self._crossed(bar, ema, direction):
                    self.stats["crosses"] += 1
                    self._setup = _Setup(direction, self.params.confirm_window,
                                         bar.low if direction > 0 else bar.high)
                    break
        return orders

    def _entry_order(self, bar: Bar, setup: _Setup, account: SpreadBetAccount) -> Order | None:
        p = self.params
        busy_order = self._working is not None and self._working.status is OrderStatus.PENDING
        if account.positions or busy_order:
            self.stats["skipped_busy"] += 1  # one trade at a time
            return None

        d = setup.direction
        point = account.model.to_price
        level = (bar.high + point(p.entry_buffer_points)) if d > 0 else (bar.low - point(p.entry_buffer_points))
        if p.stop_mode == "points":
            stop = level - d * point(p.stop_points)
        else:
            anchor = (bar.low if d > 0 else bar.high) if p.stop_mode == "pullback" else setup.extreme
            stop = anchor - d * point(p.stop_buffer_points)
        risk_points = account.model.to_points(abs(level - stop))
        if risk_points < p.min_stop_points or (p.max_stop_points is not None and risk_points > p.max_stop_points):
            self.stats["skipped_stop"] += 1
            return None

        if p.fixed_stake is not None:
            stake = p.fixed_stake
        else:
            capital = account.equity if p.risk_capital == "equity" else account.initial_cash
            stake = p.risk_pct * capital / risk_points
        tp = level + d * point(p.risk_reward * risk_points) if p.risk_reward else None

        order = Order(
            side=Side.BUY if d > 0 else Side.SELL,
            stake=stake,
            kind=OrderKind.STOP,
            price=level,
            stop_loss=stop,
            guaranteed_stop=p.guaranteed_stop,
            take_profit=tp,
            expires_after_bars=p.entry_expiry_bars,
            tag="long" if d > 0 else "short",
        )
        self._working = order
        return order
