"""Walk-forward optimisation of registered strategies across symbols and timeframes.

    python examples/optimise.py --strategy ema_pullback opening_range vwap_reversion \
        --data data/US30_SB_M1.csv data/NAS100_SB_M1.csv data/GER40_SB_M1.csv \
        --timeframes 1 3 5 15 --train-days 42 --test-days 14 --out reports/indices

For each strategy, symbol and timeframe it runs every configuration in the
strategy's grid once over all bars with full costs, then walks forward:
pick the configuration with the best t-stat of expectancy (in R) on a
trailing train window, trade it on the next test window, roll on. Only the
stitched test windows count as out-of-sample evidence. The report adds a
bootstrap CI and the deflated Sharpe ratio, which discounts the result for
the number of configurations tried.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spreadbet_backtester import resample_bars
from spreadbet_backtester.research_orders import (
    GridResult,
    bootstrap_ci,
    deflated_sharpe,
    evaluate_grid,
    oos_trades,
    per_trade_sharpe,
    r_stats,
    walk_forward_select,
)
from spreadbet_backtester.spreadbet_engine import zero_cost_config
from spreadbet_backtester.strategies import build_strategy, expand_grid, get_strategy
from spreadbet_backtester.workflow import (
    costs_for,
    load_minute_bars,
    symbol_from_path,
)

INITIAL_CASH = 10_000.0
RISK_PCT = 0.0025
RISK_CASH = INITIAL_CASH * RISK_PCT


def fmt(s: dict) -> str:
    return (f"{s['trades']:.0f} trades, exp {s['exp_r']:+.3f}R, t {s['t_stat']:+.2f}, "
            f"win {s['win_rate']:.0%}, PF {s['pf']:.2f}, total {s['total_r']:+.1f}R, maxDD {s['max_dd_r']:.1f}R")


def tag(r: GridResult) -> dict:
    return {"strategy": r.params["_strategy"], "tf": r.params["base_minutes"], **r.params["_labels"]}


def run(args) -> list[dict]:
    out = []
    for spec_path in args.data:
        sym, path = (spec_path.split("=", 1) if "=" in spec_path and not Path(spec_path).exists()
                     else (symbol_from_path(spec_path), spec_path))
        sym = sym.upper()
        bars_1m = load_minute_bars(path, sym, args.format)
        start, end = bars_1m[0].timestamp, bars_1m[-1].timestamp
        print(f"{sym}: {len(bars_1m)} 1m bars {start:%Y-%m-%d} to {end:%Y-%m-%d}", flush=True)
        res = {"symbol": sym, "start": start, "end": end, "rows": [], "results": []}
        for tf in args.timeframes:
            bars = bars_1m if tf == 1 else resample_bars(bars_1m, tf)
            cfg = costs_for(sym, tf)
            for name in args.strategy:
                spec = get_strategy(name)
                base = {**spec.symbol_defaults(sym), "base_minutes": tf, "risk_pct": RISK_PCT,
                        "risk_capital": "initial"}
                plain = {**base, "_labels": {"config": "defaults"}}
                if name == "ema_pullback":  # Aura's plain rules: no flat time or filters
                    plain = {"base_minutes": tf, "risk_pct": RISK_PCT, "risk_capital": "initial",
                             "_labels": {"config": "defaults"}}
                make = partial(build_strategy, name)
                b_on = evaluate_grid(bars, make, [plain], cfg, RISK_CASH, INITIAL_CASH)[0]
                b_off = evaluate_grid(bars, make, [plain], zero_cost_config(cfg), RISK_CASH, INITIAL_CASH)[0]
                combos = expand_grid(spec.grid, base)
                for c in combos:
                    c["_strategy"] = name
                results = evaluate_grid(bars, make, combos, cfg, RISK_CASH, INITIAL_CASH, args.workers)
                results = [r for r in results if r.params.get("_strategy")]
                folds = walk_forward_select(results, start, end, min_train_trades=args.min_trades,
                                            train_days=args.train_days, test_days=args.test_days)
                oos = r_stats([t.r for t in oos_trades(folds)])
                res["rows"].append({"strategy": name, "tf": tf, "gross": b_off.stats, "net": b_on.stats,
                                    "oos": oos, "configs": len(results)})
                res["results"].extend(results)
                print(f"  {sym} {tf:>2}m {name:<15} gross {fmt(b_off.stats)}\n"
                      f"  {'':>19}{'':<15} net   {fmt(b_on.stats)}\n"
                      f"  {'':>19}{'':<15} WF    {fmt(oos)}  ({len(results)} configs)", flush=True)
        res["folds"] = walk_forward_select(res["results"], start, end, min_train_trades=args.min_trades,
                                           train_days=args.train_days, test_days=args.test_days)
        out.append(res)
    return out


def write_report(all_res: list[dict], args) -> None:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    L = ["# Walk-forward report", "",
         f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. Strategies: {', '.join(args.strategy)}. "
         f"Timeframes: {', '.join(f'{t}m' for t in args.timeframes)}. 1R = {RISK_PCT:.2%} of "
         f"£{INITIAL_CASH:,.0f} = £{RISK_CASH:.0f}. Full costs (quoted spread, session slippage, "
         f"stop slippage, financing). Walk-forward: train {args.train_days} days, test {args.test_days} "
         f"days, pick by t-stat, at least {args.min_trades} train trades, sit out if nothing was positive.",
         ""]
    for res in all_res:
        n_trials = len(res["results"])
        L += [f"## {res['symbol']}", "", f"Data {res['start']:%Y-%m-%d} to {res['end']:%Y-%m-%d}.", "",
              "| Strategy | TF | Defaults, costs off | Defaults, costs on | Walk-forward out-of-sample |",
              "|---|---|---|---|---|"]
        for row in res["rows"]:
            L.append(f"| {row['strategy']} | {row['tf']}m | {fmt(row['gross'])} | {fmt(row['net'])} | "
                     f"{fmt(row['oos'])} |")
        oos = oos_trades(res["folds"])
        rs = [t.r for t in oos]
        s = r_stats(rs)
        lo, hi = bootstrap_ci(rs) if len(rs) > 1 else (math.nan, math.nan)
        trial_sr = [per_trade_sharpe([t.r for t in r.trades]) for r in res["results"] if len(r.trades) > 20]
        dsr = deflated_sharpe(rs, n_trials, trial_sr) if len(rs) > 2 else math.nan
        enough = [r for r in res["results"] if r.stats["trades"] >= 30] or res["results"]
        best_is = max(enough, key=lambda r: r.stats["t_stat"])
        L += ["", f"**Walk-forward choosing among all {n_trials} strategy/timeframe/config combinations: "
                  f"{fmt(s)}.** 95% bootstrap CI of expectancy {lo:+.3f}R to {hi:+.3f}R; "
                  f"deflated Sharpe {dsr:.2f} (probability the edge is real after {n_trials} trials).", "",
              "| Test window | Chosen | Train | Test |", "|---|---|---|---|"]
        for f in res["folds"]:
            if f.chosen is None:
                L.append(f"| {f.train_end:%Y-%m-%d} | nothing positive, sat out | | |")
                continue
            ts = r_stats([t.r for t in f.test_trades])
            choice = {"strategy": f.chosen["_strategy"], "tf": f.chosen["base_minutes"], **f.chosen["_labels"]}
            L.append(f"| {f.train_end:%Y-%m-%d} to {f.test_end:%Y-%m-%d} | `{json.dumps(choice)}` | "
                     f"{f.train_stats['exp_r']:+.2f}R x {f.train_stats['trades']:.0f} | "
                     f"{ts['total_r']:+.1f}R x {ts['trades']:.0f} |")
        L += ["", f"Best full-sample configuration with 30+ trades (in-sample, optimistic): "
                  f"`{json.dumps(tag(best_is))}`: "
                  f"{fmt(best_is.stats)}.", ""]
        with open(out_dir / f"{res['symbol'].lower()}_grid.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["strategy", "tf", "config", "trades", "exp_r", "t_stat", "win_rate", "pf",
                        "total_r", "max_dd_r"])
            for r in res["results"]:
                st = r.stats
                w.writerow([r.params["_strategy"], r.params["base_minutes"], json.dumps(r.params["_labels"]),
                            st["trades"], round(st["exp_r"], 4), round(st["t_stat"], 3),
                            round(st["win_rate"], 4), round(st["pf"], 3), round(st["total_r"], 2),
                            round(st["max_dd_r"], 2)])
    (out_dir / "report.md").write_text("\n".join(L))
    print(f"wrote {out_dir / 'report.md'}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategy", nargs="+", default=["ema_pullback"])
    ap.add_argument("--data", nargs="+", required=True, help="SYMBOL=path or path (1-minute CSV)")
    ap.add_argument("--format", default="mt5", choices=["mt5", "generic"])
    ap.add_argument("--timeframes", type=int, nargs="+", default=[3, 5, 15])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--train-days", type=int, default=42)
    ap.add_argument("--test-days", type=int, default=14)
    ap.add_argument("--min-trades", type=int, default=20)
    ap.add_argument("--out", default="reports/walk_forward")
    args = ap.parse_args()
    write_report(run(args), args)


if __name__ == "__main__":
    main()
