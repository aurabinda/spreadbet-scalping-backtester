"""Backtest the 20 EMA cross-and-pullback scalp on 5-minute bars, costs on vs off.

    python examples/run_ema_pullback.py                       # synthetic data
    python examples/run_ema_pullback.py --csv my_1min.csv     # your bid/ask CSV (needs the data extra)
    python examples/run_ema_pullback.py --costs examples/costs_uk100.toml --rr 2

The synthetic tape is a seeded random walk with slowly switching drift. It
has no real edge, so it only shows that the plumbing and costs behave; use
real FTSE data for an actual verdict.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spreadbet_backtester import (  # noqa: E402
    Bar,
    CostConfig,
    EmaPullbackParams,
    EmaPullbackStrategy,
    resample_bars,
    run_spreadbet_backtest,
    zero_cost_config,
)


def synthetic_1min(days: int = 60, seed: int = 11, start: date = date(2026, 1, 5)) -> list[Bar]:
    """FTSE-like 1-minute mid bars, 08:00-16:30 UTC on weekdays."""
    rng = random.Random(seed)
    price, drift, bars = 8_000.0, 0.0, []
    d, done = start, 0
    while done < days:
        if d.weekday() < 5:
            t = datetime(d.year, d.month, d.day, 8, 0, tzinfo=UTC)
            price += rng.gauss(0, 8)  # overnight gap
            for _ in range(510):
                drift = 0.98 * drift + rng.gauss(0, 0.03)  # persistent intraday trends
                path = [price]
                for _ in range(4):  # a few ticks per minute for a realistic high/low
                    path.append(path[-1] + drift / 4 + rng.gauss(0, 0.9))
                bars.append(Bar(t, "UK100", path[0], max(path), min(path), path[-1]))
                price, t = path[-1], t + timedelta(minutes=1)
            done += 1
        d += timedelta(days=1)
    return bars


def load_csv(path: str) -> list[Bar]:
    from spreadbet_backtester.data import load_bars_csv

    return [b.to_bar() for b in load_bars_csv(path, "UK100")]


def fmt(name: str, r) -> str:
    m = r.metrics()
    return (f"{name:<14} net £{m['net_pnl']:>9.0f}  ret {m['total_return']:>7.2%}  trades {m['trade_count']:>4.0f}  "
            f"win {m['win_rate']:>6.1%}  PF {m['profit_factor']:>5.2f}  avg pts {m['average_points']:>6.2f}  "
            f"maxDD {m['max_drawdown']:>7.2%}  costs £{m['total_costs']:>7.0f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="1-minute (or finer) bid/ask bar CSV, generic format")
    ap.add_argument("--costs", help="CostConfig TOML (default: built-in UK100 guesses)")
    ap.add_argument("--days", type=int, default=60)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--rr", type=float, default=3.0)
    ap.add_argument("--risk", type=float, default=0.0025)
    ap.add_argument("--stop-mode", default="pullback", choices=["pullback", "setup", "points"])
    args = ap.parse_args()

    raw = load_csv(args.csv) if args.csv else synthetic_1min(args.days, args.seed)
    bars = resample_bars(raw, 5)
    costs = CostConfig.from_toml(args.costs) if args.costs else CostConfig()
    p = EmaPullbackParams(risk_reward=args.rr, risk_pct=args.risk, stop_mode=args.stop_mode)
    print(f"{len(bars)} five-minute bars, {bars[0].timestamp:%Y-%m-%d} to {bars[-1].timestamp:%Y-%m-%d}; "
          f"RR 1:{args.rr:g}, risk {args.risk:.2%}/trade, stop {args.stop_mode}")

    strat = {}

    def factory():
        strat["s"] = EmaPullbackStrategy(p)
        return strat["s"]

    off = run_spreadbet_backtest(bars, factory, zero_cost_config(costs))
    on = run_spreadbet_backtest(bars, factory, costs)
    print(fmt("costs off", off))
    print(fmt("costs on", on))
    print("cost breakdown (£):", {k: round(v, 0) for k, v in on.costs.items()})
    print("setup funnel:", strat["s"].stats)
    stops = [abs(o.price - o.stop_loss) for o in on.orders if o.stop_loss is not None]
    if stops:
        print(f"median stop {sorted(stops)[len(stops) // 2]:.1f} pts; spread 1 pt = "
              f"{1 / (sorted(stops)[len(stops) // 2]):.0%} of 1R")

    print("\nspread sweep (slippage/financing as configured):")
    from dataclasses import replace

    for spread in (0.0, 0.5, 1.0, 2.0):
        cfg = replace(costs, spread=replace(costs.spread, mode="fixed", fixed_points=spread, session_points={}))
        print(fmt(f"spread {spread:g}pt", run_spreadbet_backtest(bars, factory, cfg)))


if __name__ == "__main__":
    main()
