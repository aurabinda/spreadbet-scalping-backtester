"""Intraday spread bet backtester with next-bar execution."""

from .analytics import infer_periods_per_year, performance_metrics, summary, trade_metrics
from .costmodel import CostConfig, SpreadBetAccount, SpreadBetCostModel
from .costs import CostModel, SimpleCostModel
from .engine import BacktestEngine, BacktestResult, run_backtest
from .execution import SimulatedBroker
from .models import Bar, FillEvent, OrderEvent, Side, SignalEvent, TradeRecord
from .portfolio import Portfolio
from .research import ParameterSweepResult, WalkForwardWindow, parameter_sweep, walk_forward
from .strategy import MovingAverageCrossStrategy, RSIMeanReversionStrategy, Strategy

__all__ = [
    "BacktestEngine",
    "BacktestResult",
    "Bar",
    "CostConfig",
    "CostModel",
    "FillEvent",
    "MovingAverageCrossStrategy",
    "OrderEvent",
    "ParameterSweepResult",
    "Portfolio",
    "RSIMeanReversionStrategy",
    "Side",
    "SignalEvent",
    "SimpleCostModel",
    "SimulatedBroker",
    "SpreadBetAccount",
    "SpreadBetCostModel",
    "Strategy",
    "TradeRecord",
    "WalkForwardWindow",
    "infer_periods_per_year",
    "parameter_sweep",
    "performance_metrics",
    "run_backtest",
    "summary",
    "trade_metrics",
    "walk_forward",
]
