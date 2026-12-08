import math

import pytest

from spreadbet_backtester import (
    MovingAverageCrossStrategy,
    infer_periods_per_year,
    parameter_sweep,
    performance_metrics,
    walk_forward,
)


def _wave(bars_factory, n=240):
    closes = [100 + 5 * math.sin(i / 8) for i in range(n)]
    opens = [closes[0]] + closes[:-1]
    return bars_factory(list(zip(opens, closes)))


def test_infer_periods_per_year_for_minute_bars(bars_factory):
    bars = bars_factory([(1, 1)] * 60)
    assert infer_periods_per_year(b.timestamp for b in bars) == 252 * 60


def test_metrics_on_flat_curve(bars_factory):
    bars = bars_factory([(1, 1)] * 3)
    metrics = performance_metrics([(b.timestamp, 100.0) for b in bars])
    assert metrics["total_return"] == 0 and metrics["sharpe_ratio"] == 0


def test_parameter_sweep_skips_invalid_and_ranks(bars_factory):
    bars = _wave(bars_factory)
    results = parameter_sweep(
        bars, MovingAverageCrossStrategy, {"fast_window": [2, 5, 10], "slow_window": [5, 20]}
    )
    assert len(results) == 4  # (5,5), (10,5) invalid
    pnls = [r.metrics["net_pnl"] for r in results]
    assert pnls == sorted(pnls, reverse=True)


def test_walk_forward_windows_do_not_overlap(bars_factory):
    bars = _wave(bars_factory)
    windows = walk_forward(
        bars,
        MovingAverageCrossStrategy,
        {"fast_window": [2, 3], "slow_window": [8, 12]},
        train_bars=100,
        test_bars=40,
    )
    assert len(windows) == 3
    for w in windows:
        assert w.train_end < w.test_start
    with pytest.raises(ValueError):
        walk_forward(bars, MovingAverageCrossStrategy, {}, train_bars=1, test_bars=10)
