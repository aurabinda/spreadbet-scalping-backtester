"""Parameter sweeps and walk-forward evaluation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from itertools import product

from .analytics import performance_metrics
from .engine import run_backtest
from .execution import SimulatedBroker
from .models import Bar
from .strategy import Strategy


@dataclass(frozen=True)
class ParameterSweepResult:
    parameters: dict[str, object]
    metrics: dict[str, float]


@dataclass(frozen=True)
class WalkForwardWindow:
    train_start: datetime
    train_end: datetime
    test_start: datetime
    test_end: datetime
    parameters: dict[str, object]
    train_metrics: dict[str, float]
    test_metrics: dict[str, float]


def parameter_sweep(
    bars: list[Bar],
    strategy_factory: Callable[..., Strategy],
    parameter_grid: Mapping[str, Iterable[object]],
    initial_cash: float = 10_000.0,
    broker: SimulatedBroker | None = None,
    rank_by: str = "net_pnl",
    periods_per_year: float | None = None,
) -> list[ParameterSweepResult]:
    """Evaluate every grid combination, best ``rank_by`` first.

    Invalid combinations (the factory raises ``ValueError``) are skipped.
    """
    names = list(parameter_grid)
    results: list[ParameterSweepResult] = []
    for values in product(*(list(parameter_grid[n]) for n in names)):
        parameters = dict(zip(names, values))
        try:
            strategy_factory(**parameters)
        except ValueError:
            continue
        result = run_backtest(
            bars, lambda p=parameters: strategy_factory(**p), initial_cash, broker
        )
        metrics = performance_metrics(result.equity_curve, result.trades, periods_per_year)
        results.append(ParameterSweepResult(parameters, metrics))
    return sorted(results, key=lambda r: r.metrics[rank_by], reverse=True)


def walk_forward(
    bars: list[Bar],
    strategy_factory: Callable[..., Strategy],
    parameter_grid: Mapping[str, Iterable[object]],
    train_bars: int,
    test_bars: int,
    initial_cash: float = 10_000.0,
    step_bars: int | None = None,
    broker: SimulatedBroker | None = None,
    rank_by: str = "net_pnl",
    periods_per_year: float | None = None,
) -> list[WalkForwardWindow]:
    """Pick parameters on each train window, then score them on the following
    test window. Each test run starts with a fresh (cold) strategy."""
    if train_bars < 2 or test_bars < 2:
        raise ValueError("train_bars and test_bars must be at least 2")
    step = step_bars or test_bars
    windows = []
    for start in range(0, len(bars) - train_bars - test_bars + 1, step):
        train = bars[start : start + train_bars]
        test = bars[start + train_bars : start + train_bars + test_bars]
        sweep = parameter_sweep(
            train, strategy_factory, parameter_grid, initial_cash, broker, rank_by, periods_per_year
        )
        if not sweep:
            raise ValueError("No valid parameter combinations in grid")
        best = sweep[0].parameters
        test_result = run_backtest(
            test, lambda best=best: strategy_factory(**best), initial_cash, broker
        )
        windows.append(
            WalkForwardWindow(
                train_start=train[0].timestamp,
                train_end=train[-1].timestamp,
                test_start=test[0].timestamp,
                test_end=test[-1].timestamp,
                parameters=best,
                train_metrics=sweep[0].metrics,
                test_metrics=performance_metrics(
                    test_result.equity_curve, test_result.trades, periods_per_year
                ),
            )
        )
    return windows
