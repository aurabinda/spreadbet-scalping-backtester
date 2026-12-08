"""Performance metrics for intraday equity curves."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime
from itertools import pairwise
from math import sqrt

from .models import TradeRecord

TRADING_DAYS_PER_YEAR = 252


def infer_periods_per_year(
    timestamps: Iterable[datetime], trading_days: int = TRADING_DAYS_PER_YEAR
) -> float:
    """Bars per year, estimated as trading days x average bars per session date."""
    per_day = Counter(ts.date() for ts in timestamps)
    if not per_day:
        raise ValueError("No timestamps given")
    return trading_days * sum(per_day.values()) / len(per_day)


def _returns(values: list[float]) -> list[float]:
    return [current / previous - 1 for previous, current in pairwise(values)]


def summary(
    equity_curve: list[tuple[datetime, float]], periods_per_year: float | None = None
) -> dict[str, float]:
    """Return, volatility, Sharpe and drawdown. Annualisation is inferred from
    the bar timestamps unless ``periods_per_year`` is given."""
    values = [value for _, value in equity_curve]
    if len(values) < 2:
        raise ValueError("At least two equity observations are required")
    if periods_per_year is None:
        periods_per_year = infer_periods_per_year(ts for ts, _ in equity_curve)
    returns = _returns(values)
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / len(returns)
    downside = sqrt(sum(min(r, 0.0) ** 2 for r in returns) / len(returns))
    peak, max_drawdown = values[0], 0.0
    for value in values:
        peak = max(peak, value)
        max_drawdown = min(max_drawdown, value / peak - 1)
    total_return = values[-1] / values[0] - 1
    return {
        "total_return": total_return,
        "net_pnl": values[-1] - values[0],
        "annualised_volatility": sqrt(variance) * sqrt(periods_per_year),
        "sharpe_ratio": 0.0 if variance == 0 else mean / sqrt(variance) * sqrt(periods_per_year),
        "sortino_ratio": 0.0 if downside == 0 else mean / downside * sqrt(periods_per_year),
        "max_drawdown": max_drawdown,
        "calmar_ratio": 0.0 if max_drawdown == 0 else total_return / abs(max_drawdown),
    }


def trade_metrics(trades: Iterable[TradeRecord]) -> dict[str, float]:
    trades = list(trades)
    profits = [t.net_profit for t in trades]
    wins = [p for p in profits if p > 0]
    losses = [p for p in profits if p < 0]
    holding = [t.holding_time.total_seconds() for t in trades]
    return {
        "trade_count": float(len(trades)),
        "win_rate": len(wins) / len(profits) if profits else 0.0,
        "profit_factor": sum(wins) / abs(sum(losses)) if losses else 0.0,
        "average_net_profit": sum(profits) / len(profits) if profits else 0.0,
        "average_points": sum(t.points for t in trades) / len(trades) if trades else 0.0,
        "average_holding_seconds": sum(holding) / len(holding) if holding else 0.0,
    }


def performance_metrics(
    equity_curve: list[tuple[datetime, float]],
    trades: Iterable[TradeRecord] = (),
    periods_per_year: float | None = None,
) -> dict[str, float]:
    return {**summary(equity_curve, periods_per_year), **trade_metrics(trades)}
