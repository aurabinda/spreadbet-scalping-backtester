from dataclasses import dataclass

import pytest
from helpers import ScriptedStrategy

from spreadbet_backtester import SimpleCostModel, SimulatedBroker, run_backtest


def test_short_round_trip_pnl_with_spread(bars_factory):
    bars = bars_factory([(100, 100), (100, 98), (95, 95), (90, 90)])
    broker = SimulatedBroker(SimpleCostModel(spread_points=1))
    result = run_backtest(bars, lambda: ScriptedStrategy({0: -2.0, 2: 0.0}), broker=broker)
    [trade] = result.trades
    assert trade.direction == -1
    assert (trade.entry_price, trade.exit_price) == (99.5, 89.5 + 1)  # sell bid, buy ask
    assert trade.gross_profit == pytest.approx(2 * 9.0)
    assert result.equity_curve[-1][1] == pytest.approx(10_000 + 18)


def test_flip_long_to_short_records_trade_and_opens_new_lot(bars_factory):
    bars = bars_factory([(100, 100), (100, 100), (110, 110), (105, 105), (105, 105)])
    result = run_backtest(bars, lambda: ScriptedStrategy({0: 1.0, 1: -1.0, 3: 0.0}))
    assert [(t.direction, t.entry_price, t.exit_price) for t in result.trades] == [
        (1, 100, 110),
        (-1, 110, 105),
    ]
    assert result.equity_curve[-1][1] == pytest.approx(10_015)


def test_newer_signal_replaces_unfilled_order(bars_factory):
    bars = bars_factory([(100, 100), (100, 100)])
    result = run_backtest(bars, lambda: ScriptedStrategy({0: 1.0}))
    assert len(result.fills) == 1


@dataclass(frozen=True)
class FinancingStub(SimpleCostModel):
    per_bar: float = 0.5

    def holding_cost(self, symbol, stake, price, start, end):
        return self.per_bar * abs(stake)


def test_holding_cost_hook_is_charged_per_bar_held(bars_factory):
    bars = bars_factory([(100, 100)] * 5)
    broker = SimulatedBroker(FinancingStub())
    result = run_backtest(bars, lambda: ScriptedStrategy({0: 2.0}), broker=broker)
    # Filled on bar 1, held across bars 1->2, 2->3, 3->4.
    assert result.total_holding_costs == pytest.approx(3 * 0.5 * 2)
    assert result.equity_curve[-1][1] == pytest.approx(10_000 - 3.0)


def test_rejects_unsorted_bars(bars_factory):
    bars = bars_factory([(1, 1), (1, 1)])
    with pytest.raises(ValueError):
        run_backtest(list(reversed(bars)), lambda: ScriptedStrategy({}))
