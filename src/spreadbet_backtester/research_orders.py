"""Robust research tools for order-based (stop entry, SL/TP) strategies.

The workflow is built to limit the usual ways a backtest lies:

* **Costs on.** Every run uses the full spread bet cost model.
* **Results in R.** Each trade's net P&L is divided by the cash risked at
  entry, so instruments and periods compare on one scale.
* **Walk-forward selection.** Parameters are chosen on a trailing train
  window only and scored on the following, unseen test window. Only the
  stitched test windows count as out-of-sample evidence.
* **Multiple testing.** The deflated Sharpe ratio (Bailey and Lopez de
  Prado, 2014) discounts the best result for the number of configurations
  tried, and a bootstrap gives a confidence interval for expectancy.

Efficiency: strategies here are causal (a decision at bar t reads bars <= t),
so a configuration's trade stream over the whole history is the same as the
concatenation of its streams over sub-windows (up to warm-up and position
carry at the window edges). :func:`evaluate_grid` therefore runs each
configuration once over all bars, and :func:`walk_forward_select` slices
those trade streams by time. Selection at a fold only reads trades that
*exited* before the train window ended.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from itertools import product
from statistics import NormalDist

from .costmodel import CostConfig
from .models import Bar
from .spreadbet_engine import OrderStrategy, run_spreadbet_backtest


@dataclass(frozen=True)
class TradeR:
    entry: datetime
    exit: datetime
    direction: int
    r: float  # net P&L / cash risked at entry
    pnl: float


# --------------------------------------------------------------------------- stats
def r_stats(rs: Sequence[float], years: float | None = None) -> dict[str, float]:
    """Expectancy and its significance for a list of R multiples."""
    n = len(rs)
    if n == 0:
        return {"trades": 0.0, "exp_r": 0.0, "t_stat": 0.0, "win_rate": 0.0, "pf": 0.0,
                "total_r": 0.0, "max_dd_r": 0.0, "trades_per_year": 0.0}
    mean = sum(rs) / n
    sd = math.sqrt(sum((r - mean) ** 2 for r in rs) / (n - 1)) if n > 1 else 0.0
    wins = sum(r for r in rs if r > 0)
    losses = -sum(r for r in rs if r < 0)
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    return {
        "trades": float(n),
        "exp_r": mean,
        "t_stat": 0.0 if sd == 0 else mean / sd * math.sqrt(n),
        "win_rate": sum(r > 0 for r in rs) / n,
        "pf": wins / losses if losses > 0 else float("inf") if wins > 0 else 0.0,
        "total_r": sum(rs),
        "max_dd_r": dd,
        "trades_per_year": n / years if years else 0.0,
    }


def bootstrap_ci(rs: Sequence[float], n_boot: int = 2000, alpha: float = 0.05,
                 seed: int = 7) -> tuple[float, float]:
    """Percentile bootstrap CI for mean R (i.i.d. resampling of trades)."""
    if len(rs) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(rs)
    means = sorted(sum(rng.choices(rs, k=n)) / n for _ in range(n_boot))
    return means[int(alpha / 2 * n_boot)], means[int((1 - alpha / 2) * n_boot) - 1]


def _moments(xs: Sequence[float]) -> tuple[float, float, float, float]:
    n = len(xs)
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / n
    sd = math.sqrt(var)
    if sd == 0:
        return m, 0.0, 0.0, 3.0
    skew = sum((x - m) ** 3 for x in xs) / n / sd**3
    kurt = sum((x - m) ** 4 for x in xs) / n / sd**4
    return m, sd, skew, kurt


def probabilistic_sharpe(xs: Sequence[float], sr_benchmark: float = 0.0) -> float:
    """P(true per-period Sharpe > benchmark), adjusting for skew and fat tails."""
    n = len(xs)
    if n < 3:
        return float("nan")
    m, sd, skew, kurt = _moments(xs)
    if sd == 0:
        return float("nan")
    sr = m / sd
    denom = math.sqrt(max(1e-12, 1 - skew * sr + (kurt - 1) / 4 * sr**2))
    return NormalDist().cdf((sr - sr_benchmark) * math.sqrt(n - 1) / denom)


def expected_max_sharpe(n_trials: int, sr_variance: float) -> float:
    """Expected best per-period Sharpe among ``n_trials`` skill-less strategies."""
    if n_trials < 2:
        return 0.0
    g = 0.5772156649
    nd = NormalDist()
    return math.sqrt(sr_variance) * ((1 - g) * nd.inv_cdf(1 - 1 / n_trials)
                                     + g * nd.inv_cdf(1 - 1 / (n_trials * math.e)))


def deflated_sharpe(xs: Sequence[float], n_trials: int, trial_sharpes: Sequence[float]) -> float:
    """Deflated Sharpe ratio: PSR against the Sharpe that luck alone would
    give the best of ``n_trials`` (variance taken from ``trial_sharpes``)."""
    if len(trial_sharpes) < 2:
        return probabilistic_sharpe(xs)
    m = sum(trial_sharpes) / len(trial_sharpes)
    var = sum((s - m) ** 2 for s in trial_sharpes) / (len(trial_sharpes) - 1)
    return probabilistic_sharpe(xs, expected_max_sharpe(n_trials, var))


def per_trade_sharpe(rs: Sequence[float]) -> float:
    if len(rs) < 2:
        return 0.0
    m, sd, _, _ = _moments(rs)
    return 0.0 if sd == 0 else m / sd


# --------------------------------------------------------------------------- runs
def trades_in_r(result, risk_cash: float) -> list[TradeR]:
    """Net P&L per closed trade in R, financing included, using a fixed cash risk."""
    by_pid: dict[int, dict] = {}
    for f in result.fills:
        d = by_pid.setdefault(f.position_id, {"pnl": 0.0})
        if f.reason == "entry":
            d["entry"], d["dir"] = f.timestamp, f.side.sign
        else:
            d["exit"] = f.timestamp
            d["pnl"] += f.realised_pnl
    # realised_pnl on exit fills is price P&L; add financing from the ledger.
    fin: dict[int, float] = {}
    for e in getattr(result, "ledger", []) or []:
        if e.kind != "pnl":
            fin[e.position_id] = fin.get(e.position_id, 0.0) + e.amount
    out = []
    for pid, d in by_pid.items():
        if "exit" not in d or "entry" not in d:
            continue
        pnl = d["pnl"] + fin.get(pid, 0.0)
        out.append(TradeR(d["entry"], d["exit"], d["dir"], pnl / risk_cash, pnl))
    out.sort(key=lambda t: t.entry)
    return out


@dataclass(frozen=True)
class GridResult:
    params: dict[str, object]
    trades: list[TradeR]
    stats: dict[str, float]


def _expand(grid: Mapping[str, Iterable[object]]) -> list[dict[str, object]]:
    names = list(grid)
    return [dict(zip(names, vals)) for vals in product(*(list(grid[n]) for n in names))]


# Worker globals so large bar lists are sent to each process once.
_W: dict[str, object] = {}


def _init_worker(bars, config, make_strategy, risk_cash, initial_cash):
    _W.update(bars=bars, config=config, make=make_strategy, risk=risk_cash, cash=initial_cash)


def _run_one(params: dict[str, object]) -> GridResult:
    bars, config = _W["bars"], _W["config"]
    make: Callable[[dict[str, object]], OrderStrategy] = _W["make"]  # type: ignore[assignment]
    try:
        make(params)
    except ValueError:
        return GridResult(params, [], r_stats([]))
    res = run_spreadbet_backtest(bars, lambda: make(params), config, _W["cash"])  # type: ignore[arg-type]
    trades = trades_in_r(res, _W["risk"])  # type: ignore[arg-type]
    return GridResult(params, trades, r_stats([t.r for t in trades]))


def evaluate_grid(
    bars: list[Bar],
    make_strategy: Callable[[dict[str, object]], OrderStrategy],
    grid: Mapping[str, Iterable[object]] | list[dict[str, object]],
    config: CostConfig,
    risk_cash: float,
    initial_cash: float = 10_000.0,
    workers: int = 1,
) -> list[GridResult]:
    """Run every configuration once over all bars (costs on).

    ``make_strategy`` must be a picklable top-level function when ``workers > 1``.
    """
    combos = grid if isinstance(grid, list) else _expand(grid)
    args = (bars, config, make_strategy, risk_cash, initial_cash)
    if workers <= 1:
        _init_worker(*args)
        return [_run_one(c) for c in combos]
    with ProcessPoolExecutor(workers, initializer=_init_worker, initargs=args) as ex:
        return list(ex.map(_run_one, combos, chunksize=max(1, len(combos) // (workers * 4))))


# ------------------------------------------------------------------ walk-forward
@dataclass(frozen=True)
class Fold:
    train_start: datetime
    train_end: datetime
    test_end: datetime
    chosen: dict[str, object] | None
    train_stats: dict[str, float]
    test_trades: list[TradeR]


def _month_add(d: datetime, months: int) -> datetime:
    y, m = divmod(d.month - 1 + months, 12)
    return d.replace(year=d.year + y, month=m + 1, day=1, hour=0, minute=0, second=0, microsecond=0)


def walk_forward_select(
    results: list[GridResult],
    start: datetime,
    end: datetime,
    train_months: int = 6,
    test_months: int = 1,
    min_train_trades: int = 30,
    objective: str = "t_stat",
    require_positive: bool = True,
    train_days: int | None = None,
    test_days: int | None = None,
) -> list[Fold]:
    """Rolling walk-forward over precomputed trade streams.

    At each fold the configuration with the best ``objective`` on trades that
    entered and exited inside ``[train_start, train_end)`` is picked, then its
    trades entered in ``[train_end, test_end)`` are the out-of-sample record.
    With ``require_positive`` a fold sits out (no trades) if no configuration
    had positive train expectancy: "don't trade" is a legitimate choice.
    ``train_days``/``test_days`` switch to day-based windows (for short data);
    windows then start at the first midnight after ``start``.
    """
    from datetime import timedelta

    folds: list[Fold] = []
    by_days = train_days is not None and test_days is not None
    if by_days:
        t0 = start.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    else:
        t0 = _month_add(start, 0) if start.day == 1 and start.hour == 0 else _month_add(start, 1)

    def advance(t: datetime, months: int, days: int | None) -> datetime:
        return t + timedelta(days=days) if by_days else _month_add(t, months)

    train_start = t0
    while True:
        train_end = advance(train_start, train_months, train_days)
        test_end = advance(train_end, test_months, test_days)
        if train_end >= end:
            break
        best, best_val, best_stats = None, -math.inf, r_stats([])
        for g in results:
            rs = [t.r for t in g.trades if train_start <= t.entry and t.exit < train_end]
            if len(rs) < min_train_trades:
                continue
            s = r_stats(rs)
            if require_positive and s["exp_r"] <= 0:
                continue
            if s[objective] > best_val:
                best, best_val, best_stats = g, s[objective], s
        test = [t for t in best.trades if train_end <= t.entry < test_end] if best else []
        folds.append(Fold(train_start, train_end, min(test_end, end),
                          best.params if best else None, best_stats, test))
        train_start = advance(train_start, test_months, test_days)
    return folds


def oos_trades(folds: list[Fold]) -> list[TradeR]:
    return [t for f in folds for t in f.test_trades]


def daily_r(trades: Sequence[TradeR], days: Sequence) -> list[float]:
    """Sum of R per calendar day (by exit), zero on days without trades."""
    by_day: dict = {}
    for t in trades:
        by_day[t.exit.date()] = by_day.get(t.exit.date(), 0.0) + t.r
    return [by_day.get(d, 0.0) for d in days]
