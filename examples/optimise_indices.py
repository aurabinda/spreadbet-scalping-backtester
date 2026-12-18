"""Walk-forward optimisation of the EMA pullback scalp on index spread bets.

    python examples/optimise_indices.py \
        --data US30=data/US30_M1.csv --data NAS100=data/NAS100_M1.csv --data GER40=data/GER40_M1.csv \
        --format mt5 --timeframes 3 5 15 --workers 4 --out reports/indices

    python examples/optimise_indices.py --synthetic   # plumbing check, no edge expected

For each symbol and timeframe it:

1. runs Aura's plain rules (baseline) with costs off and on,
2. runs every configuration in the filter grid once over all bars, costs on,
3. walk-forward: picks the best configuration on a trailing train window
   (default 6 months, by t-stat of expectancy in R), trades it on the next
   month, rolls forward, and stitches the out-of-sample months together,
4. reports out-of-sample expectancy, bootstrap CI, and the deflated Sharpe
   ratio, which discounts the result for the number of configurations tried.

Only the walk-forward out-of-sample numbers are evidence of an edge. The
best in-sample configuration is shown for reference and is optimistic by
construction.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from datetime import UTC, date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from spreadbet_backtester import (
    CostConfig,
    EmaPullbackParams,
    EmaPullbackStrategy,
    resample_bars,
)
from spreadbet_backtester.research_orders import (
    bootstrap_ci,
    daily_r,
    deflated_sharpe,
    evaluate_grid,
    oos_trades,
    per_trade_sharpe,
    probabilistic_sharpe,
    r_stats,
    walk_forward_select,
)
from spreadbet_backtester.spreadbet_engine import zero_cost_config

ROOT = Path(__file__).resolve().parents[1]
INITIAL_CASH = 10_000.0
RISK_PCT = 0.0025  # Aura: 0.25% per trade
RISK_CASH = INITIAL_CASH * RISK_PCT

# Per-symbol settings. Round-trip cost estimate = spread + entry and exit stop
# slippage at the configured base (used only by the cost-to-risk filter).
SYMBOLS = {
    "US30": {"costs": "examples/costs_us30.toml", "flat": "20:55", "rt_cost": 3.3, "tz": "Europe/London"},
    "NAS100": {"costs": "examples/costs_nas100.toml", "flat": "20:55", "rt_cost": 1.8, "tz": "Europe/London"},
    "GER40": {"costs": "examples/costs_ger40.toml", "flat": "16:25", "rt_cost": 1.8, "tz": "Europe/London"},
}

# Entry windows, UK time. EU = DAX/European open, US = US cash open + first 3 hours.
SESSIONS = {
    "all": None,
    "eu": (("07:00", "11:00"),),
    "us": (("14:30", "17:30"),),
    "eu+us": (("07:00", "11:00"), ("14:30", "17:30")),
}

GRID = {
    "session": list(SESSIONS),
    "htf_minutes": [None, 60],
    "adx_min": [None, 20.0],
    "stop": ["pullback", "atr1.0", "atr1.5"],
    "risk_reward": [1.5, 2.0, 3.0],
    "vwap_filter": [False, True],
    "max_cost_to_risk": [None, 0.25],
}


def build_params(cfg: dict) -> EmaPullbackParams:
    stop = cfg.get("stop", "pullback")
    kw = dict(
        base_minutes=cfg["tf"],
        risk_pct=RISK_PCT,
        risk_capital="initial",
        entry_sessions=SESSIONS[cfg.get("session", "all")],
        flat_time=cfg.get("flat"),
        htf_minutes=cfg.get("htf_minutes"),
        htf_period=50,
        adx_min=cfg.get("adx_min"),
        vwap_filter=cfg.get("vwap_filter", False),
        risk_reward=cfg.get("risk_reward", 3.0),
        max_cost_to_risk=cfg.get("max_cost_to_risk"),
        cost_estimate_points=cfg.get("rt_cost", 0.0),
        min_stop_points=cfg.get("min_stop_points", 2.0),
    )
    if stop.startswith("atr"):
        kw.update(stop_mode="atr", atr_stop_mult=float(stop[3:]))
    return EmaPullbackParams(**kw)


def make_strategy(cfg: dict) -> EmaPullbackStrategy:
    return EmaPullbackStrategy(build_params(cfg))


# ----------------------------------------------------------------------- data
def load_1m(path: str, fmt: str, symbol: str, spread_points: float) -> list:
    from spreadbet_backtester.data import GENERIC_BARS, MT5_BARS, frame_to_bars, read_bar_frame

    if fmt == "mt5":
        frame = read_bar_frame(path, MT5_BARS, price_side="bid", synthetic_spread=spread_points)
    else:
        frame = read_bar_frame(path, GENERIC_BARS)
    return [b.to_bar() for b in frame_to_bars(frame, symbol)]


def synthetic(symbol: str, days: int = 400, seed: int = 3) -> list:
    sys.path.insert(0, str(ROOT / "examples"))
    from run_ema_pullback import synthetic_1min

    bars = synthetic_1min(days, seed, date(2025, 1, 6))
    scale = {"US30": 5.0, "NAS100": 2.5, "GER40": 2.5}[symbol]
    from spreadbet_backtester import Bar

    return [Bar(b.timestamp, symbol, b.open * scale, b.high * scale, b.low * scale, b.close * scale)
            for b in bars]


# -------------------------------------------------------------------- report
def fmt_stats(s: dict) -> str:
    return (f"{s['trades']:.0f} trades, exp {s['exp_r']:+.3f}R, t {s['t_stat']:+.2f}, "
            f"win {s['win_rate']:.0%}, PF {s['pf']:.2f}, total {s['total_r']:+.1f}R, "
            f"maxDD {s['max_dd_r']:.1f}R")


def run_symbol(symbol: str, bars_1m: list, timeframes: list[int], workers: int,
               train_months: int, test_months: int, min_trades: int) -> dict:
    info = SYMBOLS[symbol]
    costs = CostConfig.from_toml(str(ROOT / info["costs"]))
    out: dict = {"symbol": symbol, "timeframes": {}}
    start, end = bars_1m[0].timestamp, bars_1m[-1].timestamp
    years = (end - start).days / 365.25
    all_results = []
    for tf in timeframes:
        bars = resample_bars(bars_1m, tf) if tf > 1 else bars_1m
        base_cfg = {"tf": tf, "flat": info["flat"], "rt_cost": info["rt_cost"]}

        # Baseline: Aura's plain rules (3R, pullback stop, no filters, no flat time).
        plain = {"tf": tf}
        base_on = evaluate_grid(bars, make_strategy, [plain], costs, RISK_CASH, INITIAL_CASH)[0]
        base_off = evaluate_grid(bars, make_strategy, [plain], zero_cost_config(costs),
                                 RISK_CASH, INITIAL_CASH)[0]

        combos = []
        names = list(GRID)
        from itertools import product

        for vals in product(*(GRID[n] for n in names)):
            c = dict(base_cfg)
            c.update(zip(names, vals))
            combos.append(c)
        results = evaluate_grid(bars, make_strategy, combos, costs, RISK_CASH, INITIAL_CASH, workers)
        all_results.extend((tf, r) for r in results)

        folds = walk_forward_select(results, start, end, train_months, test_months, min_trades)
        oos = oos_trades(folds)
        out["timeframes"][tf] = {
            "bars": len(bars),
            "baseline_costs_off": base_off.stats,
            "baseline_costs_on": base_on.stats,
            "configs": len(results),
            "results": results,
            "folds": folds,
            "oos": oos,
        }
        print(f"  {symbol} {tf}m: baseline off {fmt_stats(base_off.stats)}")
        print(f"  {symbol} {tf}m: baseline on  {fmt_stats(base_on.stats)}")
        print(f"  {symbol} {tf}m: WF OOS       {fmt_stats(r_stats([t.r for t in oos], years))}")

    # Walk-forward across timeframes too: each fold may pick any TF's config.
    pooled = [r for _, r in all_results]
    folds = walk_forward_select(pooled, start, end, train_months, test_months, min_trades)
    out.update(start=start, end=end, years=years, pooled_folds=folds, all_results=all_results)
    return out


def summarise(res: dict, n_trials_total: int) -> dict:
    """Out-of-sample summary with multiple-testing adjustments."""
    start, end = res["start"], res["end"]
    days = [d for d in (date.fromordinal(o) for o in range(start.date().toordinal(), end.date().toordinal() + 1))
            if d.weekday() < 5]
    folds = res["pooled_folds"]
    oos = oos_trades(folds)
    rs = [t.r for t in oos]
    oos_days = [d for d in days if folds and d >= folds[0].train_end.date()]
    dr = daily_r(oos, oos_days)
    trial_sr = [per_trade_sharpe([t.r for t in r.trades]) for _, r in res["all_results"] if len(r.trades) > 30]
    s = r_stats(rs, max(1e-9, len(oos_days) / 252))
    s["ci_low"], s["ci_high"] = bootstrap_ci(rs) if len(rs) > 1 else (math.nan, math.nan)
    s["psr_daily"] = probabilistic_sharpe(dr)
    s["dsr_trade"] = deflated_sharpe(rs, n_trials_total, trial_sr) if len(rs) > 2 else math.nan
    s["daily_sharpe_ann"] = (
        (sum(dr) / len(dr)) / (math.sqrt(sum((x - sum(dr) / len(dr)) ** 2 for x in dr) / len(dr)) or math.nan)
        * math.sqrt(252) if dr else math.nan
    )
    s["oos_return_pct"] = s["total_r"] * RISK_PCT  # simple (non-compounded) return on capital
    s["months_traded"] = sum(1 for f in folds if f.chosen)
    s["months"] = len(folds)
    return s


def write_report(results: list[dict], out_dir: Path, args) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# Index scalp walk-forward report", ""]
    lines.append(f"Generated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC. Risk {RISK_PCT:.2%} of £{INITIAL_CASH:,.0f} "
                 f"per trade (1R = £{RISK_CASH:.0f}). Costs on (spread, slippage, stop slippage, financing). "
                 f"Walk-forward: train {args.train_months} months, test {args.test_months} month, "
                 f"pick by t-stat of expectancy, minimum {args.min_trades} train trades.")
    lines.append("")
    n_total = sum(len(r["all_results"]) for r in results)
    for res in results:
        sym = res["symbol"]
        lines += [f"## {sym}", "",
                  f"Data {res['start']:%Y-%m-%d} to {res['end']:%Y-%m-%d} ({res['years']:.1f} years).", "",
                  "| TF | Baseline gross | Baseline net | WF out-of-sample (TF fixed) |", "|---|---|---|---|"]
        for tf, d in res["timeframes"].items():
            oos = r_stats([t.r for t in d["oos"]])
            lines.append(f"| {tf}m | {fmt_stats(d['baseline_costs_off'])} | {fmt_stats(d['baseline_costs_on'])} "
                         f"| {fmt_stats(oos)} |")
        s = summarise(res, n_total)
        lines += ["", f"**Walk-forward across all timeframes and configs ({len(res['all_results'])} tried): "
                      f"{fmt_stats(s)}**", "",
                  f"- 95% bootstrap CI of expectancy: {s['ci_low']:+.3f}R to {s['ci_high']:+.3f}R",
                  f"- Daily Sharpe (annualised) {s['daily_sharpe_ann']:.2f}; probabilistic Sharpe "
                  f"{s['psr_daily']:.2f}; deflated Sharpe ({n_total} trials) {s['dsr_trade']:.2f}",
                  f"- Months traded {s['months_traded']} of {s['months']}; OOS return on capital "
                  f"{s['oos_return_pct']:+.1%} (non-compounded)", ""]
        chosen = [f for f in res["pooled_folds"] if f.chosen]
        if chosen:
            lines += ["Configurations chosen per walk-forward month:", "",
                      "| Test month | TF | Session | HTF | ADX | Stop | RR | VWAP | Cost cap | Train | Test |",
                      "|---|---|---|---|---|---|---|---|---|---|---|"]
            for f in res["pooled_folds"]:
                c = f.chosen
                ts = r_stats([t.r for t in f.test_trades])
                if c is None:
                    lines.append(f"| {f.train_end:%Y-%m} | - | no trade | | | | | | | | |")
                    continue
                lines.append(f"| {f.train_end:%Y-%m} | {c['tf']}m | {c['session']} | {c['htf_minutes']} | "
                             f"{c['adx_min']} | {c['stop']} | {c['risk_reward']} | {c['vwap_filter']} | "
                             f"{c['max_cost_to_risk']} | {f.train_stats['exp_r']:+.2f}R/{f.train_stats['trades']:.0f} | "
                             f"{ts['total_r']:+.1f}R/{ts['trades']:.0f} |")
            lines.append("")
        top = sorted(res["all_results"], key=lambda x: x[1].stats["t_stat"], reverse=True)[:10]
        lines += ["Top 10 full-sample configurations (in-sample, optimistic):", "",
                  "| TF | Config | Stats |", "|---|---|---|"]
        for tf, r in top:
            p = {k: v for k, v in r.params.items() if k not in ("tf", "flat", "rt_cost")}
            lines.append(f"| {tf}m | `{json.dumps(p)}` | {fmt_stats(r.stats)} |")
        lines.append("")

        with open(out_dir / f"{sym.lower()}_grid.csv", "w", newline="") as fh:
            w = csv.writer(fh)
            keys = list(GRID)
            w.writerow(["tf", *keys, "trades", "exp_r", "t_stat", "win_rate", "pf", "total_r", "max_dd_r"])
            for tf, r in res["all_results"]:
                st = r.stats
                w.writerow([tf, *[r.params.get(k) for k in keys], st["trades"], round(st["exp_r"], 4),
                            round(st["t_stat"], 3), round(st["win_rate"], 4), round(st["pf"], 3),
                            round(st["total_r"], 2), round(st["max_dd_r"], 2)])
    (out_dir / "report.md").write_text("\n".join(lines))
    print(f"wrote {out_dir / 'report.md'}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", action="append", default=[], help="SYMBOL=path to 1-minute CSV")
    ap.add_argument("--format", default="mt5", choices=["mt5", "generic"])
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--timeframes", type=int, nargs="+", default=[3, 5, 15])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--train-months", type=int, default=6)
    ap.add_argument("--test-months", type=int, default=1)
    ap.add_argument("--min-trades", type=int, default=30)
    ap.add_argument("--quick", action="store_true", help="small grid for a smoke test")
    ap.add_argument("--out", default="reports/indices")
    args = ap.parse_args()

    if args.quick:
        GRID.update(stop=["atr1.0"], risk_reward=[2.0], vwap_filter=[False], max_cost_to_risk=[None])

    inputs = {}
    if args.synthetic:
        inputs = {s: synthetic(s) for s in SYMBOLS}
    for spec in args.data:
        sym, path = spec.split("=", 1)
        sym = sym.upper()
        cfg = CostConfig.from_toml(str(ROOT / SYMBOLS[sym]["costs"]))
        inputs[sym] = load_1m(path, args.format, sym, cfg.spread.fixed_points)
    if not inputs:
        ap.error("give --data SYMBOL=path (US30, NAS100, GER40) or --synthetic")

    results = []
    for sym, bars in inputs.items():
        print(f"{sym}: {len(bars)} 1-minute bars {bars[0].timestamp:%Y-%m-%d} to {bars[-1].timestamp:%Y-%m-%d}")
        results.append(run_symbol(sym, bars, args.timeframes, args.workers, args.train_months,
                                  args.test_months, args.min_trades))
    write_report(results, Path(args.out), args)


if __name__ == "__main__":
    main()
