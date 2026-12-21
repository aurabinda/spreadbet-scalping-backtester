# Spread bet scalping backtester

An event-driven Python backtester for intraday spread bet scalping strategies.
Ported from [python-backtest-engine](https://github.com/aurabinda/python-backtest-engine),
with its same-bar fill bug fixed and the model reworked for spread bets.

> Research software only. Not investment advice.

## Execution model (no look-ahead)

On every bar `t` the engine:

1. charges holding costs for the position carried from `t-1` into `t`,
2. fills orders queued at the close of `t-1` at bar `t`'s **open**,
3. hands the closed bar `t` to the strategy and queues any new order,
4. marks equity at bar `t`'s close.

A signal is never filled with a price from the bar that produced it. The
broker also refuses any fill whose bar is not strictly after the signal bar.
A signal on the final bar is reported in `BacktestResult.unfilled_orders`.

## Spread bet conventions

- Prices are in points, `Bar.timestamp` is an intraday `datetime`.
- Position size is a signed **stake per point** (float). Shorts are allowed.
- `Bar` carries mid OHLC plus an optional `bid` / `ask` quote at the bar open.

## Costs: the `CostModel` hook

`SimulatedBroker(cost_model=...)` takes any object implementing
`spreadbet_backtester.costs.CostModel`:

| Method | Used for |
|---|---|
| `fill_price(side, stake, bar)` | spread + slippage on each fill |
| `commission(side, stake, price)` | explicit per-fill charges |
| `holding_cost(symbol, stake, price, start, end)` | overnight financing etc., charged per bar held |

`SimpleCostModel(spread_points, slippage_points, commission_per_fill)` fills at
the quoted ask/bid (or open ± half spread when there is no quote), adds adverse
slippage, and charges no financing.

For realistic spread bet costs use `SpreadBetCostModel(CostConfig.from_toml("examples/costs_uk100.toml"))`:
session and volatility dependent spread and slippage, and daily funded bet
overnight financing. Stops, limits, guaranteed stops and margin checks live in
`SpreadBetAccount`. See [docs/cost-model.md](docs/cost-model.md).

## Research tools

- `performance_metrics`: return, net P&L, Sharpe/Sortino (annualised from the
  bar frequency via `infer_periods_per_year`), drawdown, win rate, profit
  factor, average points and holding time.
- `parameter_sweep`: grid search, invalid combinations skipped, ranked by any metric.
- `walk_forward`: rolling train/test windows with out-of-sample metrics.
  Each test window starts with a cold strategy (no warm-up yet).

## Intraday bid/ask data

`spreadbet_backtester.data` (needs `pip install -e .[data]`) loads minute bars or
quote ticks with separate bid and ask from CSV, via a configurable `CsvFormat`
(presets for Dukascopy and HistData), cleans them, resamples ticks to bars, and
converts with `BidAskBar.to_bar()` into engine `Bar`s (mid OHLC + quote at the
open). See [docs/data_loading.md](docs/data_loading.md).

## Strategies: plug in, backtest, optimise

Strategies for the spread bet loop are registered by name
(`ema_pullback`, `opening_range`, `vwap_reversion`, `template`):

```bash
python examples/backtest.py --list
python examples/backtest.py --strategy ema_pullback --data data/US30_SB_M1.csv --tf 5 --set risk_reward=2
python examples/optimise.py --strategy ema_pullback opening_range --data data/*.csv --timeframes 3 5 15
```

Both read MetaTrader 5 M1 "Bars" exports directly. To write your own, copy
`strategies/template.py` and register it. See
[docs/writing-strategies.md](docs/writing-strategies.md).

## Quick start

```bash
pip install -e .[dev]
pytest
python examples/run_synthetic_scalp.py
```
