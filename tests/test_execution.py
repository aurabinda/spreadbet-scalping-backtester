import pytest

from spreadbet_backtester import Bar, SimpleCostModel, SimulatedBroker
from spreadbet_backtester.models import OrderEvent, Side


def _order(bars, side):
    return OrderEvent(bars[0].timestamp, "UK100", side, 2.0)


def test_uses_quoted_bid_ask_plus_slippage(bars_factory):
    bars = bars_factory([(100, 100), (100, 100)], quotes=[(None, None), (99.5, 100.5)])
    broker = SimulatedBroker(SimpleCostModel(spread_points=10, slippage_points=0.25))
    assert broker.fill(_order(bars, Side.BUY), bars[1]).price == 100.75
    assert broker.fill(_order(bars, Side.SELL), bars[1]).price == 99.25


def test_falls_back_to_open_plus_half_spread(bars_factory):
    bars = bars_factory([(100, 100), (200, 200)])
    broker = SimulatedBroker(SimpleCostModel(spread_points=2, commission_per_fill=1.5))
    buy = broker.fill(_order(bars, Side.BUY), bars[1])
    sell = broker.fill(_order(bars, Side.SELL), bars[1])
    assert (buy.price, sell.price) == (201, 199)
    assert buy.commission == 1.5


def test_bar_validates_quote(bars_factory):
    ts = bars_factory([(1, 1)])[0].timestamp
    with pytest.raises(ValueError):
        Bar(ts, "X", 1, 1, 1, 1, bid=1.0)
    with pytest.raises(ValueError):
        Bar(ts, "X", 1, 1, 1, 1, bid=2.0, ask=1.0)
