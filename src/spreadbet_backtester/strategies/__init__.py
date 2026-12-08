"""Order-based strategies for :func:`spreadbet_backtester.run_spreadbet_backtest`."""

from .ema_pullback import EmaPullbackParams, EmaPullbackStrategy

__all__ = ["EmaPullbackParams", "EmaPullbackStrategy"]
