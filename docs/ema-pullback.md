# 20 EMA cross-and-pullback scalp (5-minute)

Code: `src/spreadbet_backtester/strategies/ema_pullback.py`, run with
`run_spreadbet_backtest` (`src/spreadbet_backtester/spreadbet_engine.py`).
Example: `python examples/run_ema_pullback.py [--csv file] [--costs toml] [--rr 3] [--risk 0.0025]`.

## Rules (Aura)
- BUY: green candle crosses the 20 EMA and closes above it. Within the next 2
  candles a red candle closes above the EMA; any close below the EMA cancels.
  Buy stop at that red candle's high, working on the next candle.
- SELL: mirror (red cross closing below, green candle closing below, sell stop at its low).
- Take profit 3R. Risk 0.25% of capital per trade (stake = 0.25% x equity / stop points).

## Defaults that are guesses (all in `EmaPullbackParams`)
| Parameter | Default | Meaning |
|---|---|---|
| `cross_mode` | `body` | candle opens on one side of the EMA and closes on the other (`wick`, `close` also available) |
| `stop_mode` | `pullback` | stop beyond the pullback candle's low/high (`setup` = extreme since the cross candle, `points` = fixed) |
| `stop_buffer_points` | 0.5 | extra distance beyond the stop anchor |
| `entry_buffer_points` | 0 | extra distance beyond the pullback high/low for the entry stop |
| `entry_expiry_bars` | 1 | entry stop cancelled if not hit on the next candle |
| `min_stop_points` | 2 | skip setups with a tighter stop (costs would dominate) |
| `risk_capital` | `equity` | size off current equity (compounding); `initial` for fixed |
| one trade at a time | | new triggers are skipped while a position or entry order is live |

## Execution notes
- The EMA is seeded with the SMA of the first 20 closes, and decisions use the
  EMA including the bar's own close, as on a chart. Orders go in after the bar
  closes, so the earliest fill is the next bar.
- Buy stops trigger on the ask, sell stops on the bid. With a mid-price chart
  a buy stop at the mid high triggers half a spread early. Stops fill at the
  level or at the open if the bar gaps through it, plus stop slippage.
- If a bar hits both stop and target, `fills.same_bar_priority` decides (stop first by default).
