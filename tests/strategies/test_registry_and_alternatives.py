"""Strategy registry, grid expansion and the alternative strategies."""

from datetime import UTC, datetime, timedelta
from functools import partial

import pytest

from spreadbet_backtester import Bar, run_spreadbet_backtest, zero_cost_config
from spreadbet_backtester.costmodel import OrderStatus
from spreadbet_backtester.strategies import (
    REGISTRY,
    OpeningRangeParams,
    OpeningRangeStrategy,
    build_strategy,
    expand_grid,
    get_strategy,
    parse_value,
)

# Wednesday 9 Dec 2026, London = UTC in winter.
T0 = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)


def bars(rows, start=T0, minutes=5):
    return [Bar(start + timedelta(minutes=minutes * i), "US30", *r) for i, r in enumerate(rows)]


def test_registered_strategies_build_with_defaults_and_grid():
    for name, spec in REGISTRY.items():
        assert spec.build({}) is not None
        combos = expand_grid(spec.grid, {"base_minutes": 5})
        assert combos and all("_labels" in c for c in combos)
        build_strategy(name, combos[0])  # labels are ignored, params valid


def test_expand_grid_merges_dict_choices_and_labels():
    combos = expand_grid({"stop": [{"label": "atr", "stop_mode": "atr", "atr_stop_mult": 1.5}],
                          "risk_reward": [2.0, 3.0]}, {"base_minutes": 3})
    assert len(combos) == 2
    assert combos[0]["stop_mode"] == "atr" and combos[0]["atr_stop_mult"] == 1.5
    assert combos[0]["_labels"] == {"stop": "atr", "risk_reward": "2.0"}
    assert combos[1]["base_minutes"] == 3


def test_unknown_parameter_is_an_error():
    with pytest.raises(ValueError, match="unknown parameter"):
        get_strategy("ema_pullback").make_params({"no_such_thing": 1})


def test_parse_value():
    assert parse_value("1.5") == 1.5 and parse_value("none") is None and parse_value("true") is True
    assert parse_value('[["14:30","17:30"]]') == (("14:30", "17:30"),)
    assert parse_value("atr") == "atr"


def test_strategy_loaded_by_module_path():
    REGISTRY.pop("template")
    spec = get_strategy("spreadbet_backtester.strategies.template:SPEC")
    assert spec.name == "template" and REGISTRY["template"] is spec


# ---------------------------------------------------------------- opening range
FLAT = [(100, 100.5, 99.5, 100)] * 24  # 14:00-16:00 warm-up for ATR


def orb(rows, **kw):
    params = {"session_open": "16:00", "range_minutes": 10, "entry_until": "17:00",
              "flat_time": "20:55", "atr_period": 3, "min_stop_points": 0.0, **kw}
    holder = {}

    def factory():
        holder["s"] = OpeningRangeStrategy(OpeningRangeParams(**params))
        return holder["s"]

    return run_spreadbet_backtest(bars(rows), factory, zero_cost_config()), holder["s"]


def test_orb_places_both_stops_after_range_and_cancels_the_other():
    rng = [(100, 103, 99, 102), (102, 104, 101, 103)]  # 16:00-16:10 range 99-104
    breakout = [(103, 110, 103, 109)]  # buy stop 104 fills
    after = [(109, 112, 108, 111)] * 3
    result, s = orb(FLAT + rng + breakout + after)
    longs = [o for o in result.orders if o.tag == "orb_long"]
    shorts = [o for o in result.orders if o.tag == "orb_short"]
    assert longs[0].price == 104 and longs[0].stop_loss == 99
    assert longs[0].status is OrderStatus.FILLED
    assert shorts[0].status is OrderStatus.CANCELLED and s.stats["oco_cancels"] == 1
    assert longs[0].take_profit == pytest.approx(104 + 2 * 5)


def test_orb_one_range_per_day():
    rows = FLAT + [(100, 103, 99, 102), (102, 104, 101, 103)] + [(103, 103.5, 102, 103)] * 20
    _, s = orb(rows)
    assert s.stats["ranges"] == 1


# ---------------------------------------------------------------- vwap reversion
def test_vwap_reversion_fades_a_stretch_with_a_limit_order():
    spec = get_strategy("vwap_reversion")
    params = {"atr_period": 3, "band_atr": 1.5, "stop_atr": 1.0, "flat_time": None,
              "min_stop_points": 0.0, "vwap_reset": "00:00"}
    rows = [(100, 101, 99, 100)] * 10 + [(100, 106, 100, 106)]  # close far above VWAP
    result = run_spreadbet_backtest(bars(rows), partial(build_strategy, spec.name, params), zero_cost_config())
    (order,) = result.orders
    assert order.side.sign == -1 and order.kind.value == "limit" and order.price == 106
    assert order.take_profit < order.price < order.stop_loss
