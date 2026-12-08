"""The spread bet cost model plugged into the scaffold engine through its CostModel hook."""

from datetime import UTC, datetime, timedelta

import pytest

from spreadbet_backtester import (
    Bar,
    CostConfig,
    SignalEvent,
    SimulatedBroker,
    SpreadBetCostModel,
    run_backtest,
)
from spreadbet_backtester.costmodel import FinancingConfig, SlippageConfig, SpreadConfig

TUE_10 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


class Scripted:
    def __init__(self, targets):
        self.targets, self.i = targets, -1

    def on_bar(self, bar):
        self.i += 1
        if self.i in self.targets:
            return SignalEvent(bar.timestamp, bar.symbol, self.targets[self.i])
        return None


def _config(**fin):
    return CostConfig(
        spread=SpreadConfig(fixed_points=1.0, session_points={}),
        slippage=SlippageConfig(base_points=0.0, vol_coefficient=0.0),
        financing=FinancingConfig(benchmark_rate=0.04, admin_fee=0.025, **fin),
    )


def test_round_trip_pays_one_spread_through_engine():
    bars = [Bar(TUE_10 + timedelta(minutes=i), "UK100", 8000, 8000, 8000, 8000) for i in range(4)]
    broker = SimulatedBroker(cost_model=SpreadBetCostModel(_config()))
    result = run_backtest(bars, lambda: Scripted({0: 2.0, 1: 0.0}), broker=broker)
    assert [f.price for f in result.fills] == pytest.approx([8000.5, 7999.5])
    assert result.trades[0].net_profit == pytest.approx(-2.0)
    assert result.total_commissions == 0.0


def test_quoted_bid_ask_from_scaffold_bar_is_used():
    cfg = CostConfig(spread=SpreadConfig(mode="quoted"),
                     slippage=SlippageConfig(base_points=0.0, vol_coefficient=0.0))
    bars = [Bar(TUE_10 + timedelta(minutes=i), "UK100", 8000, 8001, 7999, 8000, bid=7999.6, ask=8000.4)
            for i in range(3)]
    broker = SimulatedBroker(cost_model=SpreadBetCostModel(cfg))
    result = run_backtest(bars, lambda: Scripted({0: -1.0}), broker=broker)
    assert result.fills[0].price == pytest.approx(7999.6)


def test_overnight_financing_charged_by_engine():
    bars = [
        Bar(TUE_10, "UK100", 8000, 8000, 8000, 8000),
        Bar(TUE_10 + timedelta(minutes=1), "UK100", 8000, 8000, 8000, 8000),
        Bar(TUE_10 + timedelta(days=1), "UK100", 8000, 8000, 8000, 8000),
    ]
    broker = SimulatedBroker(cost_model=SpreadBetCostModel(_config()))
    result = run_backtest(bars, lambda: Scripted({0: 1.0}), broker=broker)
    assert result.total_holding_costs == pytest.approx(8000 * 0.065 / 365)
