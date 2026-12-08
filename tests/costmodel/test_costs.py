from dataclasses import replace
from datetime import datetime, time, timedelta, timezone

import pytest

from spreadbet_backtester.costmodel import (
    CostConfig,
    CostModel,
    FinancingConfig,
    InstrumentConfig,
    MarginConfig,
    Order,
    OrderKind,
    OrderStatus,
    QuoteBar,
    Side,
    SlippageConfig,
    SpreadBetAccount,
    SpreadConfig,
    try_fill,
)

UTC = timezone.utc
T0 = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)  # Tuesday, London session (UTC == London in winter)

NO_SLIP = SlippageConfig(base_points=0.0, vol_coefficient=0.0)


def cfg(**kw) -> CostConfig:
    base = CostConfig(slippage=NO_SLIP, spread=SpreadConfig(fixed_points=1.0, session_points={}))
    return replace(base, **kw)


def bar(o, h, l, c, ts=T0, **kw) -> QuoteBar:
    return QuoteBar(ts, o, h, l, c, **kw)


# ---------------------------------------------------------------- spread
def test_fixed_spread_market_buy_pays_half_spread():
    m = CostModel(cfg())
    fill = try_fill(m, bar(100, 101, 99, 100), Side.BUY, OrderKind.MARKET)
    assert fill.price == pytest.approx(100.5)
    fill = try_fill(m, bar(100, 101, 99, 100), Side.SELL, OrderKind.MARKET)
    assert fill.price == pytest.approx(99.5)


def test_session_spread_override_applies_out_of_hours():
    m = CostModel(cfg(spread=SpreadConfig(fixed_points=1.0, session_points={"pre_open": 4.0})))
    early = T0.replace(hour=6)
    assert m.session_of(early) == "pre_open"
    assert m.spread_points(bar(100, 101, 99, 100, ts=early)) == 4.0
    assert m.spread_points(bar(100, 101, 99, 100)) == 1.0


def test_quoted_spread_uses_bid_ask_with_markup_and_floor():
    m = CostModel(cfg(spread=SpreadConfig(mode="quoted", markup_points=0.5, min_points=0.0)))
    b = bar(100, 101, 99, 100, bid_open=99.8, bid_high=100.8, bid_low=98.8, bid_close=99.8,
            ask_open=100.2, ask_high=101.2, ask_low=99.2, ask_close=100.2)
    assert m.spread_points(b) == pytest.approx(0.9)
    bid, ask = m.quotes(b)
    assert ask.open == pytest.approx(100.45)
    assert bid.open == pytest.approx(99.55)


def test_fx_point_size_converts_pnl():
    m = CostModel(cfg(instrument=InstrumentConfig(symbol="EURUSD", point_size=0.0001)))
    assert m.pnl(Side.BUY, 2.0, 1.0850, 1.0860) == pytest.approx(20.0)
    assert m.notional(1.0, 1.0850) == pytest.approx(10850)


# -------------------------------------------------------------- slippage
def test_slippage_scales_with_session_and_range():
    sc = SlippageConfig(base_points=0.2, session_multipliers={"london": 1.0, "open": 2.5},
                        vol_coefficient=0.1, stop_multiplier=2.0)
    m = CostModel(cfg(slippage=sc))
    b = bar(100, 104, 100, 102)  # range 4
    assert m.slippage_points(b, OrderKind.MARKET) == pytest.approx(0.2 + 0.4)
    assert m.slippage_points(b, OrderKind.STOP) == pytest.approx(2 * 0.6)
    assert m.slippage_points(b, OrderKind.LIMIT) == 0.0
    assert m.slippage_points(b, OrderKind.GUARANTEED_STOP) == 0.0
    b_open = bar(100, 104, 100, 102, ts=T0.replace(hour=8, minute=0))
    assert m.slippage_points(b_open, OrderKind.MARKET) == pytest.approx(0.5 + 0.4)


# --------------------------------------------------------- order fills
def test_buy_stop_gap_fills_at_open_not_stop():
    m = CostModel(cfg())
    # ask = mid + 0.5. Stop at 105, bar opens at ask 108.5.
    fill = try_fill(m, bar(108, 110, 107, 109), Side.BUY, OrderKind.STOP, 105)
    assert fill.price == pytest.approx(108.5)


def test_guaranteed_stop_fills_at_level_through_a_gap():
    m = CostModel(cfg())
    fill = try_fill(m, bar(90, 92, 88, 91), Side.SELL, OrderKind.GUARANTEED_STOP, 95)
    assert fill.price == 95


def test_limit_gets_price_improvement_on_gap_and_no_fill_when_not_touched():
    m = CostModel(cfg())
    fill = try_fill(m, bar(95, 96, 94, 95), Side.BUY, OrderKind.LIMIT, 98)
    assert fill.price == pytest.approx(95.5)
    assert try_fill(m, bar(100, 101, 99.6, 100), Side.BUY, OrderKind.LIMIT, 99.9) is None


# -------------------------------------------------------------- financing
def test_rollover_days_counts_friday_as_three():
    m = CostModel(cfg())
    tue_10 = T0
    wed_10 = T0 + timedelta(days=1)
    assert m.rollover_days(tue_10, tue_10 + timedelta(hours=1)) == 0
    assert m.rollover_days(tue_10, wed_10) == 1
    fri_10 = datetime(2026, 12, 11, 10, tzinfo=UTC)
    mon_10 = datetime(2026, 12, 14, 10, tzinfo=UTC)
    assert m.rollover_days(fri_10, mon_10) == 3


def test_financing_long_pays_short_receives_or_pays_net():
    fc = FinancingConfig(benchmark_rate=0.04, admin_fee=0.025)
    m = CostModel(cfg(financing=fc))
    long_cost = m.financing_cost(Side.BUY, 2.0, 8000, 1)
    assert long_cost == pytest.approx(2 * 8000 * 0.065 / 365)
    short_cost = m.financing_cost(Side.SELL, 2.0, 8000, 1)
    assert short_cost == pytest.approx(-2 * 8000 * 0.015 / 365)  # short receives
    m2 = CostModel(cfg(financing=replace(fc, benchmark_rate=0.01)))
    assert m2.financing_cost(Side.SELL, 2.0, 8000, 1) > 0  # fee > rate: short pays


def test_account_charges_financing_when_held_over_rollover():
    fc = FinancingConfig(benchmark_rate=0.04, admin_fee=0.025)
    acct = SpreadBetAccount(CostModel(cfg(financing=fc)), initial_cash=100_000)
    acct.submit(Order(Side.BUY, stake=1.0))
    acct.on_bar(bar(8000, 8001, 7999, 8000))
    acct.on_bar(bar(8000, 8001, 7999, 8000, ts=T0 + timedelta(days=1)))
    assert acct.cost_summary()["financing"] == pytest.approx(8000 * 0.065 / 365)


# ------------------------------------------------------------- account
def test_next_bar_fill_and_round_trip_costs():
    acct = SpreadBetAccount(CostModel(cfg()), initial_cash=10_000)
    acct.submit(Order(Side.BUY, stake=2.0))
    acct.on_bar(bar(100, 101, 99, 100))  # entry at ask open 100.5
    pid = next(iter(acct.positions))
    acct.close(pid)
    acct.on_bar(bar(100, 101, 99, 100, ts=T0 + timedelta(minutes=1)))  # exit at bid 99.5
    assert not acct.positions
    assert acct.cash == pytest.approx(10_000 - 2.0 * 1.0)  # one full spread at £2/pt
    assert acct.cost_summary()["spread"] == pytest.approx(2.0)


def test_fractional_stake_rounding_and_minimum():
    model = CostModel(cfg(instrument=InstrumentConfig(min_stake=0.5, stake_step=0.1)))
    acct = SpreadBetAccount(model)
    assert acct.submit(Order(Side.BUY, stake=0.75)).stake == pytest.approx(0.7)
    assert acct.submit(Order(Side.BUY, stake=0.3)).status is OrderStatus.REJECTED


def test_short_with_stop_distance_and_take_profit():
    acct = SpreadBetAccount(CostModel(cfg()), initial_cash=10_000)
    acct.submit(Order(Side.SELL, stake=1.0, stop_distance=5, take_profit_distance=3))
    acct.on_bar(bar(100, 100.2, 99.8, 100))  # sell at bid 99.5, stop 104.5, tp 96.5
    pos = next(iter(acct.positions.values()))
    assert pos.stop_level == pytest.approx(104.5)
    assert pos.take_profit == pytest.approx(96.5)
    fills = acct.on_bar(bar(99, 99, 95, 96, ts=T0 + timedelta(minutes=1)))  # ask low 95.5
    assert fills[0].reason == "take_profit"
    assert fills[0].price == pytest.approx(96.5)
    assert acct.cash == pytest.approx(10_003)


def test_same_bar_stop_and_target_uses_stop_first():
    acct = SpreadBetAccount(CostModel(cfg()), initial_cash=10_000)
    acct.submit(Order(Side.BUY, stake=1.0, stop_distance=2, take_profit_distance=2))
    acct.on_bar(bar(100, 100, 100, 100))  # entry 100.5, stop 98.5, tp 102.5
    fills = acct.on_bar(bar(100, 105, 95, 100, ts=T0 + timedelta(minutes=1)))
    assert fills[0].reason == "stop"
    assert fills[0].price == pytest.approx(98.5)


def test_guaranteed_stop_charges_premium_on_trigger_and_caps_loss():
    model = CostModel(cfg())
    acct = SpreadBetAccount(model, initial_cash=10_000)
    acct.submit(Order(Side.BUY, stake=1.0, stop_distance=25, guaranteed_stop=True))
    acct.on_bar(bar(8000, 8000, 8000, 8000))  # entry 8000.5, GSL 7975.5
    fills = acct.on_bar(bar(7900, 7905, 7890, 7900, ts=T0 + timedelta(minutes=1)))  # gap below
    assert fills[0].reason == "guaranteed_stop"
    assert fills[0].price == pytest.approx(7975.5)
    premium = model.config.guaranteed_stop.premium_points
    assert acct.cash == pytest.approx(10_000 - 25 - premium)


def test_gsl_too_close_is_rejected():
    acct = SpreadBetAccount(CostModel(cfg()), initial_cash=10_000)
    o = acct.submit(Order(Side.BUY, stake=1.0, stop_distance=5, guaranteed_stop=True))
    acct.on_bar(bar(8000, 8000, 8000, 8000))
    assert o.status is OrderStatus.REJECTED
    assert "minimum distance" in o.reject_reason


def test_margin_check_rejects_oversized_bet():
    acct = SpreadBetAccount(CostModel(cfg(margin=MarginConfig(margin_factor=0.05))), initial_cash=1_000)
    # £10/pt on 8000 = £80k notional, needs £4,000 margin.
    o = acct.submit(Order(Side.BUY, stake=10.0))
    acct.on_bar(bar(8000, 8000, 8000, 8000))
    assert o.status is OrderStatus.REJECTED
    assert "insufficient margin" in o.reject_reason
    ok = acct.submit(Order(Side.BUY, stake=2.0))  # needs £800
    acct.on_bar(bar(8000, 8000, 8000, 8000, ts=T0 + timedelta(minutes=1)))
    assert ok.status is OrderStatus.FILLED


def test_margin_close_out_at_fifty_percent():
    acct = SpreadBetAccount(CostModel(cfg()), initial_cash=1_000)
    acct.submit(Order(Side.BUY, stake=2.0))  # margin £800
    acct.on_bar(bar(8000, 8000, 8000, 8000))
    # A 350 point drop: equity = 1000 - 2*351 = 298 < 0.5 * margin(2*7650*0.05=765)
    fills = acct.on_bar(bar(7650, 7650, 7650, 7650, ts=T0 + timedelta(minutes=1)))
    assert fills and fills[0].reason == "margin_close_out"
    assert not acct.positions


def test_pending_limit_waits_and_expires():
    acct = SpreadBetAccount(CostModel(cfg()), initial_cash=10_000)
    o = acct.submit(Order(Side.BUY, stake=1.0, kind=OrderKind.LIMIT, price=90, expires_after_bars=2))
    acct.on_bar(bar(100, 101, 99, 100))
    assert o.status is OrderStatus.PENDING
    acct.on_bar(bar(100, 101, 99, 100, ts=T0 + timedelta(minutes=1)))
    assert o.status is OrderStatus.EXPIRED


def test_config_from_dict_round_trip():
    c = CostConfig.from_dict({
        "spread": {"fixed_points": 0.8, "session_points": {"open": 2.0}},
        "financing": {"rollover_time": "23:00", "admin_fee": 0.03},
        "instrument": {"sessions": [{"name": "all", "start": "00:00", "end": "00:00"}]},
    })
    assert c.spread.fixed_points == 0.8
    assert c.financing.rollover_time == time(23, 0)
    assert c.financing.long_rate() == pytest.approx(0.0375 + 0.03)
    assert c.instrument.sessions[0].name == "all"
    with pytest.raises(ValueError):
        CostConfig.from_dict({"spread": {"bogus": 1}})


def test_adapter_matches_scaffold_protocol():
    from types import SimpleNamespace

    from spreadbet_backtester.costmodel.adapter import SpreadBetCostModel

    fc = FinancingConfig(benchmark_rate=0.04, admin_fee=0.025)
    cm = SpreadBetCostModel(cfg(financing=fc))
    scaffold_bar = SimpleNamespace(timestamp=T0, open=100.0, high=101.0, low=99.0, close=100.0)
    long_side = SimpleNamespace(sign=1)
    short_side = SimpleNamespace(sign=-1)
    assert cm.fill_price(long_side, 1.0, scaffold_bar) == pytest.approx(100.5)
    assert cm.fill_price(short_side, 1.0, scaffold_bar) == pytest.approx(99.5)
    assert cm.commission(long_side, 1.0, 100.0) == 0.0
    assert cm.holding_cost("UK100", -2.0, 8000, T0, T0 + timedelta(days=1)) == pytest.approx(
        -2 * 8000 * 0.015 / 365)
    assert cm.holding_cost("UK100", 2.0, 8000, T0, T0 + timedelta(minutes=5)) == 0.0


def test_example_toml_loads():
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "examples" / "costs_uk100.toml"
    c = CostConfig.from_toml(str(path))
    assert c.financing.no_rollover_weekdays == (5, 6)
    assert c.spread.session_points["pre_open"] == 4.0


def test_adapter_reads_open_bid_ask_fields():
    from types import SimpleNamespace

    from spreadbet_backtester.costmodel.adapter import SpreadBetCostModel, to_quote_bar

    cm = SpreadBetCostModel(cfg(spread=SpreadConfig(mode="quoted")))
    b = SimpleNamespace(timestamp=T0, open=100.0, high=102.0, low=99.0, close=101.0, bid=99.9, ask=100.1)
    qb = to_quote_bar(b)
    assert qb.has_quotes and qb.ask_high == pytest.approx(102.1) and qb.bid_low == pytest.approx(98.9)
    assert cm.fill_price(SimpleNamespace(sign=1), 1.0, b) == pytest.approx(100.1)
    assert cm.fill_price(SimpleNamespace(sign=-1), 1.0, b) == pytest.approx(99.9)
