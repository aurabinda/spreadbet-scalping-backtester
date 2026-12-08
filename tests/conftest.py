from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from spreadbet_backtester import Bar

START = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)


def make_bars(opens_closes, symbol="UK100", minutes=1, quotes=None):
    """Build 1-minute bars from (open, close) pairs."""
    bars = []
    for i, (o, c) in enumerate(opens_closes):
        bid, ask = quotes[i] if quotes else (None, None)
        bars.append(
            Bar(
                START + timedelta(minutes=minutes * i),
                symbol,
                o,
                max(o, c),
                min(o, c),
                c,
                bid=bid,
                ask=ask,
            )
        )
    return bars


@pytest.fixture
def bars_factory():
    return make_bars
