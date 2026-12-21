"""Aura's 20 EMA cross-and-pullback rules, checked on hand-built bars.

ema_period=3 (alpha 0.5) keeps the EMA easy to follow by hand.
"""

from datetime import UTC, datetime, timedelta

import pytest

from spreadbet_backtester import (
    Bar,
    CostConfig,
    EmaPullbackParams,
    EmaPullbackStrategy,
    resample_bars,
    run_spreadbet_backtest,
    zero_cost_config,
)
from spreadbet_backtester.costmodel import OrderStatus

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)  # Tuesday, London session
FLAT = [(100, 100, 100, 100)] * 3  # seeds EMA at 100


def bars(ohlc):
    return [Bar(T0 + timedelta(minutes=5 * i), "UK100", *row) for i, row in enumerate(ohlc)]


def params(**kw):
    base = dict(ema_period=3, stop_buffer_points=0.5, min_stop_points=0.0)
    base.update(kw)
    return EmaPullbackParams(**base)


def run(ohlc, config=None, **kw):
    holder = {}

    def factory():
        holder["s"] = EmaPullbackStrategy(params(**kw))
        return holder["s"]

    result = run_spreadbet_backtest(bars(ohlc), factory, config or zero_cost_config(), 10_000.0)
    return result, holder["s"]


# Cross: open 99 < EMA, close 103 > EMA (EMA -> 101.5).
CROSS_UP = (99, 103.5, 98.5, 103)
# Red candle closing above EMA (EMA -> 102.25): buy stop 105, stop 102.5-0.5 = 102.
PULLBACK_RED = (104, 105, 102.5, 103)
LONG_SETUP = FLAT + [CROSS_UP, PULLBACK_RED]


def test_ema_seeded_with_sma_then_exponential():
    s = EmaPullbackStrategy(params())
    for c in (1, 2, 3, 7):
        s._update_ema(c)
    assert s.ema == pytest.approx(0.5 * 7 + 0.5 * 2)


def test_long_entry_stop_and_3r_target():
    result, strat = run(LONG_SETUP + [(103, 106, 103, 105.5), (105.5, 115, 105, 114)])
    (order,) = result.orders
    assert order.price == 105 and order.stop_loss == 102 and order.take_profit == pytest.approx(114)
    # 0.25% of £10,000 over a 3 point stop.
    assert order.stake == pytest.approx(round(25 / 3 - 0.005, 2), abs=0.01)
    (trade,) = result.trades
    assert trade.direction == 1 and trade.entry_price == 105 and trade.exit_price == pytest.approx(114)
    # Fill happens on the bar after the pullback candle, never on it.
    assert trade.entry_timestamp == T0 + timedelta(minutes=25)
    assert strat.stats["triggers"] == 1


def test_loss_is_about_quarter_percent_of_capital():
    result, _ = run(LONG_SETUP + [(103, 106, 103, 104), (104, 104, 101, 101)])
    (trade,) = result.trades
    assert trade.exit_price == 102
    assert trade.net_profit == pytest.approx(-25, abs=0.1)


def test_candle_closing_below_ema_cancels_setup():
    # The red close below the EMA cancels the long; it is also a bearish cross,
    # whose short setup the next green close above the EMA cancels in turn.
    result, strat = run(FLAT + [CROSS_UP, (103, 103, 99, 100), (100, 110, 100, 109)])
    assert result.orders == [] and strat.stats["cancelled"] == 2


def test_no_red_candle_within_two_bars_means_no_trade():
    green = [(103, 104.5, 102.8, 104), (104, 105.5, 103.8, 105)]
    red_too_late = (106, 106.5, 104.8, 105.5)
    result, strat = run(FLAT + [CROSS_UP] + green + [red_too_late, (105, 110, 105, 109)])
    assert result.orders == [] and strat.stats["timed_out"] == 1


def test_red_candle_on_second_bar_counts():
    result, _ = run(FLAT + [CROSS_UP, (103, 104.5, 102.8, 104), (104.5, 105, 103.5, 104)])
    assert len(result.orders) == 1 and result.orders[0].price == 105


def test_unfilled_entry_expires_after_one_candle():
    result, _ = run(LONG_SETUP + [(103, 104.9, 102.5, 104), (104, 110, 104, 109)])
    (order,) = result.orders
    assert order.status is OrderStatus.EXPIRED and result.trades == []


def test_short_is_the_mirror():
    cross_down = (101, 101.5, 96.5, 97)  # EMA -> 98.5
    green_below = (96, 97.5, 95, 97)  # EMA -> 97.75 > 97; sell stop 95, stop 97.5+0.5 = 98
    result, _ = run(FLAT + [cross_down, green_below, (97, 97, 94, 94.5), (94.5, 95, 85, 86)])
    (order,) = result.orders
    assert order.price == 95 and order.stop_loss == 98 and order.take_profit == pytest.approx(86)
    (trade,) = result.trades
    assert trade.direction == -1 and trade.exit_price == pytest.approx(86)


def test_min_stop_filter_skips_tight_setups():
    result, strat = run(LONG_SETUP + [(103, 106, 103, 105)], min_stop_points=5)
    assert result.orders == [] and strat.stats["skipped_stop"] == 1


def test_costs_reduce_the_same_trade():
    tape = LONG_SETUP + [(103, 106, 103, 105.5), (105.5, 115, 105, 114)]
    gross, _ = run(tape)
    net, _ = run(tape, config=CostConfig())
    assert net.trades[0].net_profit < gross.trades[0].net_profit
    assert net.costs["spread"] > 0 and sum(gross.costs.values()) == 0


def test_resample_1m_to_5m():
    one_min = [Bar(T0 + timedelta(minutes=i), "UK100", 100 + i, 101 + i, 99 + i, 100.5 + i,
                   volume=1, bid=99.5 + i, ask=100.5 + i) for i in range(10)]
    five = resample_bars(one_min, 5)
    assert [b.timestamp for b in five] == [T0, T0 + timedelta(minutes=5)]
    assert (five[0].open, five[0].high, five[0].low, five[0].close) == (100, 105, 99, 104.5)
    assert five[0].bid == 99.5 and five[0].volume == 5


# ---------------------------------------------------------------- optional filters
def test_entry_session_filter_blocks_setups_outside_window():
    result, strat = run(LONG_SETUP + [(103, 106, 103, 105.5)], entry_sessions=(("14:30", "17:30"),))
    assert result.orders == [] and strat.stats["skipped_filter"] == 1


def test_entry_session_filter_allows_setups_inside_window():
    # Pullback candle 09:20-09:25 UTC = London time in December.
    result, _ = run(LONG_SETUP + [(103, 106, 103, 105.5)], entry_sessions=(("09:00", "10:00"),))
    assert len(result.orders) == 1


def test_cost_to_risk_cap_skips_tight_stops():
    # 3 point stop, 1.5 point round-trip cost = 50% of 1R.
    result, strat = run(LONG_SETUP + [(103, 106, 103, 105.5)], max_cost_to_risk=0.25,
                        cost_estimate_points=1.5)
    assert result.orders == [] and strat.stats["skipped_cost"] == 1


def test_max_hold_bars_closes_at_market_next_bar():
    drift = [(105.5, 106.5, 105, 106)] * 4
    result, strat = run(LONG_SETUP + [(103, 106, 103, 105.5)] + drift, max_hold_bars=2)
    (trade,) = result.trades
    assert strat.stats["time_exits"] == 1
    # Entered on bar 5 (09:25); held through bars 5 and 6, closed at bar 7's open.
    assert trade.exit_timestamp == T0 + timedelta(minutes=35)


def test_flat_time_closes_position():
    drift = [(105.5, 106.5, 105, 106)] * 4
    # Bar 6 (09:30-09:35) closes at 09:35 London: flat from then.
    result, strat = run(LONG_SETUP + [(103, 106, 103, 105.5)] + drift, flat_time="09:35")
    (trade,) = result.trades
    assert strat.stats["flat_exits"] == 1
    assert trade.exit_timestamp == T0 + timedelta(minutes=35)


def test_atr_stop_mode_places_stop_by_atr():
    # ATR(2) at the pullback close: TRs 0, 0, 0, 5 (cross), 2.5 (pullback) -> 0, 0, 2.5, 2.5.
    result, _ = run(LONG_SETUP, stop_mode="atr", atr_period=2, atr_stop_mult=2.0)
    (order,) = result.orders
    assert order.price - order.stop_loss == pytest.approx(2 * 2.5)
