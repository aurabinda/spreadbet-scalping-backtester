"""Backtest one strategy on one or more symbols, costs on and off.

    python examples/backtest.py --list
    python examples/backtest.py --strategy ema_pullback --data data/US30_SB_M1.csv --tf 5
    python examples/backtest.py --strategy ema_pullback --data data/US30_SB_M1.csv --tf 15 \
        --set stop_mode=atr --set atr_stop_mult=1.5 --set risk_reward=2 \
        --set 'entry_sessions=[["14:30","17:30"]]' --trades trades.csv

``--data`` takes ``SYMBOL=path`` or just a path whose name contains the symbol
(US30, NAS100, GER40, ...). ``--set key=value`` overrides any parameter of
the strategy's Params dataclass (numbers, true/false, none, JSON lists).
Per-symbol defaults from the strategy's registration (session times, flat
time) apply unless you override them.
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import asdict
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spreadbet_backtester import resample_bars, run_spreadbet_backtest
from spreadbet_backtester.research_orders import r_stats, trades_in_r
from spreadbet_backtester.spreadbet_engine import zero_cost_config
from spreadbet_backtester.strategies import (
    REGISTRY,
    build_strategy,
    get_strategy,
    parse_value,
)
from spreadbet_backtester.workflow import (
    costs_for,
    load_minute_bars,
    symbol_from_path,
)


def parse_data(specs: list[str]) -> dict[str, str]:
    out = {}
    for spec in specs:
        if "=" in spec and not Path(spec).exists():
            sym, path = spec.split("=", 1)
        else:
            sym, path = symbol_from_path(spec), spec
        out[sym.upper()] = path
    return out


def fmt(s: dict) -> str:
    return (f"{s['trades']:>4.0f} trades  exp {s['exp_r']:+.3f}R  t {s['t_stat']:+.2f}  win {s['win_rate']:.0%}  "
            f"PF {s['pf']:.2f}  total {s['total_r']:+.1f}R  maxDD {s['max_dd_r']:.1f}R")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true", help="list registered strategies")
    ap.add_argument("--strategy", default="ema_pullback")
    ap.add_argument("--data", nargs="+", default=[], help="SYMBOL=path or path (1-minute CSV)")
    ap.add_argument("--format", default="mt5", choices=["mt5", "generic"])
    ap.add_argument("--tf", type=int, default=5, help="bar length in minutes")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--cash", type=float, default=10_000.0)
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--trades", help="write the costs-on trade list to this CSV")
    args = ap.parse_args()

    if args.list:
        for name, spec in REGISTRY.items():
            print(f"{name:<16} {spec.description}")
        return
    spec = get_strategy(args.strategy)
    if not args.data:
        ap.error("give --data")

    overrides = {}
    for kv in args.set:
        k, v = kv.split("=", 1)
        overrides[k] = parse_value(v)

    rows = []
    for sym, path in parse_data(args.data).items():
        bars = load_minute_bars(path, sym, args.format, start=args.start, end=args.end)
        if args.tf > 1:
            bars = resample_bars(bars, args.tf)
        params = {**spec.symbol_defaults(sym), "base_minutes": args.tf, **overrides}
        p = spec.make_params(params)
        risk_cash = getattr(p, "risk_pct", 0.0025) * args.cash
        make = partial(build_strategy, spec.name, params)
        cfg = costs_for(sym, args.tf)
        on = run_spreadbet_backtest(bars, make, cfg, args.cash)
        off = run_spreadbet_backtest(bars, make, zero_cost_config(cfg), args.cash)
        t_on, t_off = trades_in_r(on, risk_cash), trades_in_r(off, risk_cash)
        print(f"\n{sym} {args.tf}m  {bars[0].timestamp:%Y-%m-%d} to {bars[-1].timestamp:%Y-%m-%d}  "
              f"{len(bars)} bars  strategy {spec.name}")
        changed = {k: v for k, v in asdict(p).items() if k in params}
        print(f"  params: {changed}")
        print(f"  costs off: {fmt(r_stats([t.r for t in t_off]))}")
        print(f"  costs on:  {fmt(r_stats([t.r for t in t_on]))}")
        m = on.metrics()
        print(f"  costs on £: net {m['net_pnl']:+.0f}  return {m['total_return']:+.2%}  "
              f"max drawdown {m['max_drawdown']:.2%}")
        print(f"  cost breakdown £: { {k: round(v) for k, v in on.costs.items()} }")
        for t in t_on:
            rows.append([sym, t.entry.isoformat(), t.exit.isoformat(), t.direction, round(t.r, 4),
                         round(t.pnl, 2)])

    if args.trades:
        with open(args.trades, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["symbol", "entry", "exit", "direction", "r", "pnl"])
            w.writerows(rows)
        print(f"\nwrote {len(rows)} trades to {args.trades}")


if __name__ == "__main__":
    main()
