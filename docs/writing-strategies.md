# Writing, swapping and testing strategies

Strategies plug into the spread bet loop (`run_spreadbet_backtest`) and are
registered by name, so the command line tools can run any of them without
code changes.

## Registered strategies

| Name | File | Idea |
|---|---|---|
| `ema_pullback` | `strategies/ema_pullback.py` | Aura's 20 EMA cross + pullback candle, stop entry at its high/low. Optional filters: sessions, 60m trend, ADX, VWAP, ATR stops, cost-to-risk cap, flat time, max hold |
| `opening_range` | `strategies/opening_range.py` | Opening range breakout at the cash open (14:30 UK for US30/NAS100, 08:00 UK for GER40), one trade a day |
| `vwap_reversion` | `strategies/vwap_reversion.py` | Fade stretches beyond k x ATR from the session VWAP with a limit order, target the VWAP |
| `template` | `strategies/template.py` | Copy-me example: N-bar breakout with ATR stop |

`python examples/backtest.py --list` prints them.

## Run one backtest

```bash
python examples/backtest.py --strategy ema_pullback --data data/US30_SB_M1.csv --tf 5
python examples/backtest.py --strategy ema_pullback --data data/*.csv --tf 15 \
    --set stop_mode=atr --set atr_stop_mult=1.5 --set risk_reward=2 \
    --set 'entry_sessions=[["14:30","17:30"]]' --trades trades.csv
```

- `--data` takes MT5 "Bars" exports (Symbols > Bars > M1 > Export). The
  symbol comes from the file name (US30, NAS100, GER40) or `SYMBOL=path`.
- `--tf` resamples the 1-minute bars (3, 5, 15, ...).
- `--set key=value` overrides any field of the strategy's Params dataclass.
- Output: costs off vs on, in R (1R = 0.25% of capital) and £, plus the cost breakdown.

## Optimise with walk-forward

```bash
python examples/optimise.py --strategy ema_pullback opening_range vwap_reversion \
    --data data/*.csv --timeframes 1 3 5 15 --train-days 42 --test-days 14 --out reports/wf
```

Every configuration in each strategy's `grid` runs once over all bars with
costs on. Then a rolling walk-forward picks the best configuration on the
last `train-days` (by t-stat of expectancy) and trades it on the next
`test-days`. Only those unseen test windows count. `report.md` adds a
bootstrap confidence interval and the deflated Sharpe ratio, which discounts
for the number of configurations tried. With a few months of data the
confidence intervals are wide: treat a positive result as a lead to re-test
on new data, not as proof.

## Add a strategy

1. Copy `src/spreadbet_backtester/strategies/template.py` to a new file.
2. Put every tunable setting in the frozen `Params` dataclass (defaults = your rules).
3. Implement `on_bar(bar, account) -> list[Order]`:
   - `bar` has just closed. Orders you return fill from the next bar on.
   - Read `account.positions`, `account.pending`, `account.equity`; don't submit yourself.
   - Indicators that update bar by bar: `spreadbet_backtester.indicators`
     (`EMA`, `ATR`, `ADX`, `RSI`, `SessionVWAP`, `HigherTimeframeEMA`).
   - Order types: market, stop and limit entries with `stop_loss`/`take_profit`
     (prices) or `stop_distance`/`take_profit_distance` (points); close with
     `Order(pos.side.opposite, pos.stake, close_position_id=pos.id)`.
   - Size with `risk_stake(account, risk_pct, risk_points)` for fixed % risk.
4. Register a `StrategySpec` in `strategies/__init__.py` with a small `grid`
   and any `per_symbol` defaults (session times, flat time). Or keep it in
   your own package and run it with `--strategy my_pkg.my_module:SPEC`.
5. Add a test with a handful of hand-built bars (see `tests/strategies/`).

### Grid rules of thumb

- Keep grids small and choices meaningful (a few values per dimension).
  Each extra configuration raises the bar the deflated Sharpe sets.
- Group settings that only make sense together as one dict choice:
  `{"label": "atr1.5", "stop_mode": "atr", "atr_stop_mult": 1.5}`.
- Prefer settings with an economic reason (session liquidity, trend regime,
  cost-to-risk) over arbitrary indicator thresholds.

## Costs

`workflow.costs_for(symbol, timeframe)` loads `examples/costs_<symbol>.toml`,
uses the spread recorded in the data (never below the config minimum) and
scales the volatility part of slippage to the bar length. Add a new market
by adding a TOML and an entry in `workflow.COST_FILES`.
