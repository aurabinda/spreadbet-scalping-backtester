# Intraday bid/ask data

`spreadbet_backtester.data` loads minute bars or quote ticks with **separate bid and ask
prices**, so a scalping backtest buys at the ask, sells at the bid, and the spread cost
comes from the data.

## Records
- `BidAskBar(timestamp, symbol, bid_open..bid_close, ask_open..ask_close, volume)`
  with `mid_*`, `spread` and `open/high/low/close` (mid) properties.
- `QuoteTick(timestamp, symbol, bid, ask, bid_size=None, ask_size=None)`.

Timestamps are tz-aware UTC. A bar is labelled by its **open time** and covers
`[t, t + period)`; its close is only known at `t + period`.

## Loading
```python
from spreadbet_backtester.data import (
    read_tick_frame, read_bar_frame, ticks_to_bars, load_bars_csv,
    CsvFormat, HISTDATA_M1, DUKASCOPY_BARS, read_side_frame, merge_bid_ask,
)

ticks = read_tick_frame("sample_data/synthetic_ftse_ticks.csv")   # bid, ask, sizes
bars = ticks_to_bars(ticks, "1min")                              # empty minutes dropped, not filled
records = load_bars_csv("sample_data/synthetic_ftse_1min.csv", "UK100")
engine_bars = [r.to_bar() for r in records]   # mid OHLC, bid/ask = quote at bar open

# Your broker's layout: map canonical -> source columns, give the source timezone.
fmt = CsvFormat(timestamp_cols=("Date", "Time"), timezone="Europe/London",
                columns={"bid_close": "BidClose", ...})

# Single-sided data (HistData is bid-only): add an assumed spread, in price units.
eurusd = read_bar_frame("DAT_ASCII_EURUSD_M1_2024.csv", HISTDATA_M1,
                        price_side="bid", synthetic_spread=0.00008)
eurusd.attrs["synthetic_spread"]   # 8e-05 -> the spread was assumed, not observed

# Dukascopy exports one file per side.
bars = merge_bid_ask(read_side_frame("bid.csv", DUKASCOPY_BARS),
                     read_side_frame("ask.csv", DUKASCOPY_BARS))
```

## Cleaning
Every frame is sorted, has duplicate bar timestamps removed (last wins), and checks
for NaN, non-positive prices, high < low, open/close outside the range and crossed
quotes. `on_bad_rows="drop"` (default, with a warning), `"raise"` or `"keep"`.
Counts are in `frame.attrs["quality"]`.

## Assumptions to check
- The `DUKASCOPY_*` and `HISTDATA_M1` presets are from public format descriptions,
  not tested against real downloads.
- HistData timestamps are treated as fixed UTC-5 (EST, no daylight saving).
- Tick volume for bars defaults to tick count; `volume="size"` sums quote sizes.
- `sample_data/` is synthetic (random walk around 7700, 1 or 2 point spread), not market data.
