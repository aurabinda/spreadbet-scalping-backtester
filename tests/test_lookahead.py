"""Regression tests for the same-bar fill bug in python-backtest-engine.

The old engine filled a signal at the open of the very bar whose close
produced it. These tests pin the fix: fills happen on the next bar.
"""

import pytest
from helpers import SameBarOracle, ScriptedStrategy

from spreadbet_backtester import SimulatedBroker, run_backtest
from spreadbet_backtester.models import OrderEvent, Side


def test_signal_fills_at_next_bar_open(bars_factory):
    bars = bars_factory([(100, 101), (102, 103), (104, 105), (106, 107)])
    result = run_backtest(bars, lambda: ScriptedStrategy({1: 2.0}))
    [fill] = result.fills
    assert fill.order_timestamp == bars[1].timestamp
    assert fill.timestamp == bars[2].timestamp
    assert fill.price == bars[2].open  # not bars[1].open
    assert fill.stake == 2.0


def test_signal_on_last_bar_is_left_unfilled(bars_factory):
    bars = bars_factory([(100, 101), (101, 102)])
    result = run_backtest(bars, lambda: ScriptedStrategy({1: 1.0}))
    assert result.fills == []
    assert len(result.unfilled_orders) == 1
    assert result.equity_curve[-1][1] == 10_000.0


def test_equity_on_signal_bar_is_unaffected_by_that_signal(bars_factory):
    bars = bars_factory([(100, 100), (100, 150), (150, 150)])
    result = run_backtest(bars, lambda: ScriptedStrategy({1: 1.0}))
    # Same-bar fill would have booked +50 on bar 1.
    assert [v for _, v in result.equity_curve] == [10_000.0, 10_000.0, 10_000.0]


def test_same_bar_oracle_cannot_profit(bars_factory):
    # Alternating up/down bars; each bar opens where the last closed.
    pairs, price = [], 100.0
    for i in range(40):
        move = 1.0 if i % 2 == 0 else -1.0
        pairs.append((price, price + move))
        price += move
    bars = bars_factory(pairs)
    result = run_backtest(bars, SameBarOracle)
    # With same-bar fills this strategy would earn +1 point on every bar.
    assert result.equity_curve[-1][1] < 10_000.0


def test_broker_rejects_fill_on_signal_bar(bars_factory):
    bar = bars_factory([(100, 101)])[0]
    order = OrderEvent(bar.timestamp, bar.symbol, Side.BUY, 1.0)
    with pytest.raises(ValueError, match="Look-ahead"):
        SimulatedBroker().fill(order, bar)
