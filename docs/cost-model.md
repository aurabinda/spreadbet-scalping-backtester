# Spread bet cost model

`spreadbet_backtester.costmodel` models what a UK spread bet actually costs. It
uses only the standard library, so it works with any bar-by-bar engine.

## What is modelled

| Cost / rule | How | Parameters |
|---|---|---|
| Dealing spread | Buys fill on the ask, sells on the bid. Either the data's bid/ask (`mode="quoted"`) or a fixed spread with per-session overrides. | `spread.*` |
| Slippage | `(base × session multiplier + vol_coefficient × bar range) × order type multiplier`. Limits and guaranteed stops never slip. | `slippage.*` |
| Overnight funding | Daily funded bet: notional × (benchmark ± admin fee) / 365 for each rollover crossed. Friday counts 3 days. Shorts receive benchmark − fee (and pay when the fee is bigger). | `financing.*` |
| Guaranteed stop | Fills exactly at the stop even through a gap. Premium charged on trigger (or on open). Minimum distance enforced. | `guaranteed_stop.*` |
| Margin | Margin = notional × factor (capped at max loss for GSL trades). Orders that need more than free margin are rejected. All positions close when equity < 50% of margin used. | `margin.*` |
| Stakes | Fractional £/point, rounded down to `stake_step`, rejected below `min_stake`. | `instrument.*` |
| Stops/limits | Entry by market, limit or stop. Attached stop loss and take profit by level or distance. Gaps fill at the open (worse for stops, better for limits). If one bar hits both, stop first by default. | `fills.same_bar_priority` |

Every value with `GUESS` in `config.py` or `examples/costs_uk100.toml` is a
placeholder. Check it against your broker's product details before trusting a result.

## Using it

```python
from spreadbet_backtester.costmodel import CostConfig, CostModel, Order, Side, SpreadBetAccount

config = CostConfig.from_toml("examples/costs_uk100.toml")
account = SpreadBetAccount(CostModel(config), initial_cash=10_000)

for bar in bars:                      # QuoteBar or any object with the same fields
    fills = account.on_bar(bar)       # fills orders submitted on earlier bars
    if signal(bar):
        account.submit(Order(Side.SELL, stake=1.5, stop_distance=8, take_profit_distance=12))

print(account.cost_summary())         # £ paid in spread, slippage, financing, GSL premium
```

Orders submitted after bar *t* can only fill on bar *t+1*.

To sweep a cost, change one field: `dataclasses.replace(config, spread=replace(config.spread, fixed_points=1.5))`.

## Plugging into the scaffold broker

```python
from spreadbet_backtester import CostConfig, SimulatedBroker, SpreadBetCostModel, run_backtest

broker = SimulatedBroker(cost_model=SpreadBetCostModel(CostConfig.from_toml("examples/costs_uk100.toml")))
result = run_backtest(bars, MyStrategy, broker=broker)
```

`SpreadBetCostModel` implements the engine's `fill_price / commission / holding_cost`
hook: spread (the bar's `bid`/`ask` when present), slippage and overnight funding.
The engine only places market orders, so stops, guaranteed stops and margin
checks are applied by `SpreadBetAccount`, not by `run_backtest` yet.

## Tests

```
python -m pytest tests/costmodel
```
