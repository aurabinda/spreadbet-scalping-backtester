"""Run an MA-cross scalper on synthetic 1-minute bars and sweep the spread."""

import random
from datetime import UTC, datetime, timedelta

from spreadbet_backtester import (
    Bar,
    MovingAverageCrossStrategy,
    SimpleCostModel,
    SimulatedBroker,
    performance_metrics,
    run_backtest,
)


def synthetic_bars(n=3_000, seed=7):
    rng = random.Random(seed)
    start = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
    price, bars = 8_000.0, []
    for i in range(n):
        close = price + rng.gauss(0, 2.0)
        bars.append(
            Bar(
                start + timedelta(minutes=i),
                "UK100",
                price,
                max(price, close) + 0.5,
                min(price, close) - 0.5,
                close,
            )
        )
        price = close
    return bars


if __name__ == "__main__":
    bars = synthetic_bars()
    for spread in (0.0, 1.0, 2.0):
        broker = SimulatedBroker(SimpleCostModel(spread_points=spread, slippage_points=0.25))
        result = run_backtest(
            bars, lambda: MovingAverageCrossStrategy(5, 20, stake=2.0), broker=broker
        )
        m = performance_metrics(result.equity_curve, result.trades)
        print(
            f"spread={spread:>4}: net_pnl={m['net_pnl']:>9.2f} trades={m['trade_count']:>4.0f} "
            f"win_rate={m['win_rate']:.2%} sharpe={m['sharpe_ratio']:.2f}"
        )
