"""R statistics, deflated Sharpe and walk-forward selection."""

from datetime import UTC, datetime, timedelta

import pytest

from spreadbet_backtester.research_orders import (
    GridResult,
    TradeR,
    bootstrap_ci,
    deflated_sharpe,
    expected_max_sharpe,
    probabilistic_sharpe,
    r_stats,
    walk_forward_select,
)

T0 = datetime(2025, 1, 1, tzinfo=UTC)


def test_r_stats_basic():
    s = r_stats([2.0, -1.0, -1.0, 2.0])
    assert s["exp_r"] == pytest.approx(0.5)
    assert s["pf"] == pytest.approx(2.0)
    assert s["win_rate"] == 0.5
    assert s["max_dd_r"] == pytest.approx(-2.0)


def test_bootstrap_ci_brackets_mean():
    rs = [1.0, -1.0] * 50 + [1.0] * 10
    lo, hi = bootstrap_ci(rs)
    assert lo < sum(rs) / len(rs) < hi


def test_more_trials_raise_the_bar():
    assert expected_max_sharpe(1000, 0.01) > expected_max_sharpe(10, 0.01) > 0
    xs = [0.3, -0.1, 0.2, -0.2, 0.25, 0.1, -0.05, 0.15] * 10
    assert deflated_sharpe(xs, 1000, [0.0, 0.2, -0.2, 0.1]) < probabilistic_sharpe(xs)


def _trades(month_rs):
    out = []
    for m, rs in enumerate(month_rs):
        for i, r in enumerate(rs):
            t = T0.replace(month=m + 1) + timedelta(days=i + 1)
            out.append(TradeR(t, t + timedelta(hours=1), 1, r, r * 25))
    return out


def test_walk_forward_picks_on_train_only_and_scores_next_month():
    # A wins Jan-Feb then fails in Mar; B is flat-ish then wins in Mar.
    a = GridResult({"name": "A"}, _trades([[1, 0.5] * 3, [1, -0.5] * 3, [-1] * 5, [-1] * 5]), {})
    b = GridResult({"name": "B"}, _trades([[0.1, -0.1] * 3, [0.1, 0.0] * 3, [2] * 5, [2] * 5]), {})
    folds = walk_forward_select([a, b], T0, T0.replace(month=5), train_months=2, test_months=1,
                                min_train_trades=5)
    first = folds[0]
    assert first.train_end == T0.replace(month=3)
    assert first.chosen == {"name": "A"}  # best train t-stat, even though it fails next month
    assert sum(t.r for t in first.test_trades) == -5
    assert all(t.entry >= first.train_end for t in first.test_trades)


def test_walk_forward_sits_out_when_nothing_positive():
    a = GridResult({"name": "A"}, _trades([[-1] * 5, [-1] * 5, [1] * 5]), {})
    folds = walk_forward_select([a], T0, T0.replace(month=4), 2, 1, 5)
    assert folds[0].chosen is None and folds[0].test_trades == []
