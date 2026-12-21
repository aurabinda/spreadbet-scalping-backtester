"""Streaming indicators: reference values and no look-ahead."""

from datetime import UTC, datetime, timedelta

import pytest

from spreadbet_backtester.indicators import ADX, ATR, EMA, RSI, HigherTimeframeEMA, SessionVWAP

T0 = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)


def test_ema_matches_pandas_style_recursion():
    e = EMA(3)
    vals = [e.update(x) for x in (1, 2, 3, 4, 5)]
    assert vals[:2] == [None, None]
    assert vals[2] == pytest.approx(2.0)
    assert vals[3] == pytest.approx(3.0)  # 0.5*4 + 0.5*2
    assert vals[4] == pytest.approx(4.0)


def test_atr_wilder():
    a = ATR(2)
    a.update(10, 8, 9)  # TR 2
    assert a.update(12, 9, 11) == pytest.approx(2.5)  # TR 3 -> SMA(2,3)
    assert a.update(11, 10, 10.5) == pytest.approx((2.5 + 1) / 2)  # TR max(1, 0, 1) = 1


def test_adx_high_in_steady_trend():
    a = ADX(5)
    for i in range(60):
        a.update(100 + i + 1, 100 + i, 100 + i + 0.8)
    assert a.value is not None and a.value > 90
    assert a.plus_di > a.minus_di


def test_rsi_bounds():
    r = RSI(3)
    for x in (1, 2, 3, 4, 5):
        r.update(x)
    assert r.value == 100.0


def test_vwap_resets_each_session():
    v = SessionVWAP("UTC")
    v.update(T0, 12, 8, 10, 1)
    assert v.update(T0 + timedelta(minutes=5), 22, 18, 20, 1) == pytest.approx(15)
    assert v.update(T0 + timedelta(days=1), 32, 28, 30, 1) == pytest.approx(30)


def test_htf_ema_only_uses_completed_bars():
    h = HigherTimeframeEMA(period=1, minutes=15)  # period 1: EMA == last completed close
    t = T0  # 09:00, 5-minute bars
    assert h.update(t, 1.0, 5) is None
    assert h.update(t + timedelta(minutes=5), 2.0, 5) is None
    # The 09:10 bar closes at 09:15 and completes the 09:00-09:15 HTF bar.
    assert h.update(t + timedelta(minutes=10), 3.0, 5) == 3.0
    # Next HTF bar in progress: value unchanged until it completes.
    assert h.update(t + timedelta(minutes=15), 9.0, 5) == 3.0
    assert h.update(t + timedelta(minutes=20), 8.0, 5) == 3.0
    assert h.update(t + timedelta(minutes=25), 7.0, 5) == 7.0
    assert h.slope == 4.0


def test_htf_ema_handles_missing_last_bar():
    h = HigherTimeframeEMA(period=1, minutes=15)
    h.update(T0, 1.0, 5)
    h.update(T0 + timedelta(minutes=5), 2.0, 5)  # 09:10 bar missing
    assert h.update(T0 + timedelta(minutes=15), 5.0, 5) == 2.0
