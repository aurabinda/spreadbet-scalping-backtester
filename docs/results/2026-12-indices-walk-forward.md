# Index scalping strategies on Pepperstone data: walk-forward results (Dec 2026)

Data: Pepperstone UK MT5 M1 exports, US30_SB and NAS100_SB 9 Sep to 21 Dec 2026,
GER40_SB 1 Sep to 21 Dec 2026 (~100k one-minute bars each, ~3.5 months).
Costs: spread as quoted in the export (US30 2.0, NAS100 1.0, GER40 0.9 in hours,
never below the config minimum), session-dependent market and stop slippage
calibrated on Aura's US30 fills, overnight financing. 1R = 0.25% of £10,000.

Reproduce:

```bash
python examples/optimise.py --strategy ema_pullback opening_range vwap_reversion \
    --data US30_SB_M1_*.csv NAS100_SB_M1_*.csv GER40_SB_M1_*.csv \
    --timeframes 1 3 5 15 --train-days 42 --test-days 14 --workers 4 --out reports/wf
```

## Verdict

No configuration of the three strategies shows an edge after costs that
survives out-of-sample testing. Optimising further on this data would be
curve fitting.

| | US30 | NAS100 | GER40 |
|---|---|---|---|
| Aura's rules, 5m, costs off | +0.035R/trade (t 0.4) | -0.094R (t -1.2) | -0.118R (t -1.4) |
| Aura's rules, 5m, costs on | -0.228R (t -2.7) | -0.296R (t -3.8) | -0.370R (t -4.3) |
| Walk-forward out-of-sample, choosing among 3,328 configs | -0.245R x 62 trades | +0.015R x 178 | -0.082R x 36 |
| 95% CI of that expectancy | -0.54 to +0.09R | -0.17 to +0.20R | -0.44 to +0.29R |
| Deflated Sharpe | 0.00 | 0.00 | 0.00 |

What the grid says (median expectancy of each choice across all symbols and timeframes):

- **The plain EMA pullback has no gross edge.** Before costs it is roughly
  break-even on 5m and loses on 1m (-0.12 to -0.25R, t below -2.5): buying the
  break of a 1-minute pullback candle tends to buy the local top.
- **Costs scale with how tight the stop is.** Round-trip costs take about
  0.4R per trade on 1m bars, 0.2-0.25R on 5m and 0.04-0.2R on 15m. Wider stops help
  everywhere: ATR x 1.5 stops have median -0.14R against -0.45R for the
  pullback-candle stop.
- **Filters barely move the median.** Session windows, ADX, VWAP side and the
  60-minute trend filter each shift median expectancy by 0.05R or less. Only
  0.2% of the 5,590 EMA pullback configurations with 20+ trades have t > 2,
  fewer than the ~2.5% chance alone would produce.
- **Opening range breakout is the closest to break-even**: 31% of
  configurations positive, best region = stop at the other side of a 30-minute
  range with the 60-minute trend filter (median -0.02R). GER40 ORB with default
  settings made +0.06R/trade after costs (79 trades, t 0.45): not significant.
- **VWAP mean reversion loses** on every symbol and timeframe after costs.

## Why this is not enough data to find a small edge

A real edge of +0.1R per trade with the typical spread of R outcomes needs
about 400 trades to reach t = 2. Three and a half months gives 30-130 trades
per configuration on 5-15 minute bars, and the walk-forward only has about 9
weeks of test windows. The best in-sample configurations (t 1.7-2.4 on 32-44
trades) are what luck produces when 3,328 configurations are tried.

## Next steps

1. Export more history: in MT5, Tools > Options > Charts > "Max bars in chart"
   = Unlimited, reopen the M1 chart and scroll back, then export again. Aim for 2+ years.
2. Re-test only these pre-registered leads on the new data, with no re-tuning
   before the out-of-sample check:
   - opening range breakout, 30-minute range, range stop, 60-minute trend filter, 2R
   - EMA pullback on 5m with ATR x 1.5 stops (lowest cost share of R)
3. Record a day of MT5 bid/ask ticks in the US open to check whether the M1
   export's spread (the bar's minimum) understates the in-hours spread.

---

## Full walk-forward report

Generated 2026-12-21 17:18 UTC. Strategies: ema_pullback, opening_range, vwap_reversion. Timeframes: 1m, 3m, 5m, 15m. 1R = 0.25% of £10,000 = £25. Full costs (quoted spread, session slippage, stop slippage, financing). Walk-forward: train 42 days, test 14 days, pick by t-stat, at least 20 train trades, sit out if nothing was positive.

### US30

Data 2026-09-09 to 2026-12-21.

| Strategy | TF | Defaults, costs off | Defaults, costs on | Walk-forward out-of-sample |
|---|---|---|---|---|
| ema_pullback | 1m | 967 trades, exp -0.249R, t -5.12, win 19%, PF 0.68, total -240.9R, maxDD -242.7R | 466 trades, exp -0.685R, t -10.16, win 15%, PF 0.38, total -319.4R, maxDD -320.6R | 73 trades, exp -0.549R, t -3.56, win 16%, PF 0.41, total -40.1R, maxDD -40.3R |
| opening_range | 1m | 52 trades, exp -0.070R, t -0.52, win 31%, PF 0.85, total -3.7R, maxDD -10.2R | 52 trades, exp -0.120R, t -0.87, win 31%, PF 0.76, total -6.2R, maxDD -12.3R | 14 trades, exp +0.369R, t +0.96, win 50%, PF 1.81, total +5.2R, maxDD -5.3R |
| vwap_reversion | 1m | 3087 trades, exp -0.043R, t -1.00, win 20%, PF 0.94, total -132.2R, maxDD -181.6R | 1355 trades, exp -0.281R, t -4.77, win 18%, PF 0.68, total -380.4R, maxDD -383.7R | 29 trades, exp -0.939R, t -5.97, win 3%, PF 0.11, total -27.2R, maxDD -27.2R |
| ema_pullback | 3m | 605 trades, exp -0.116R, t -1.74, win 22%, PF 0.85, total -70.0R, maxDD -89.3R | 595 trades, exp -0.415R, t -6.40, win 20%, PF 0.57, total -247.1R, maxDD -255.8R | 63 trades, exp -0.437R, t -2.77, win 22%, PF 0.48, total -27.5R, maxDD -28.2R |
| opening_range | 3m | 52 trades, exp -0.052R, t -0.38, win 33%, PF 0.89, total -2.7R, maxDD -9.6R | 52 trades, exp -0.102R, t -0.74, win 31%, PF 0.79, total -5.3R, maxDD -11.5R | 14 trades, exp +0.385R, t +0.99, win 50%, PF 1.85, total +5.4R, maxDD -5.1R |
| vwap_reversion | 3m | 1431 trades, exp -0.068R, t -1.38, win 23%, PF 0.90, total -96.8R, maxDD -105.5R | 1487 trades, exp -0.183R, t -3.82, win 21%, PF 0.76, total -272.2R, maxDD -276.7R | 98 trades, exp -0.034R, t -0.24, win 37%, PF 0.94, total -3.3R, maxDD -12.6R |
| ema_pullback | 5m | 360 trades, exp +0.035R, t +0.40, win 26%, PF 1.05, total +12.7R, maxDD -47.3R | 387 trades, exp -0.228R, t -2.70, win 24%, PF 0.74, total -88.2R, maxDD -112.4R | 77 trades, exp -0.111R, t -0.69, win 31%, PF 0.84, total -8.5R, maxDD -16.2R |
| opening_range | 5m | 52 trades, exp -0.063R, t -0.47, win 33%, PF 0.86, total -3.3R, maxDD -10.0R | 52 trades, exp -0.111R, t -0.81, win 31%, PF 0.78, total -5.8R, maxDD -11.9R | 14 trades, exp +0.372R, t +0.97, win 50%, PF 1.82, total +5.2R, maxDD -5.2R |
| vwap_reversion | 5m | 989 trades, exp -0.053R, t -1.02, win 25%, PF 0.92, total -52.9R, maxDD -62.1R | 1015 trades, exp -0.147R, t -2.87, win 24%, PF 0.79, total -149.2R, maxDD -154.7R | 79 trades, exp +0.010R, t +0.09, win 43%, PF 1.02, total +0.8R, maxDD -8.1R |
| ema_pullback | 15m | 120 trades, exp -0.067R, t -0.48, win 23%, PF 0.90, total -8.1R, maxDD -23.3R | 122 trades, exp -0.175R, t -1.26, win 23%, PF 0.77, total -21.3R, maxDD -30.8R | 42 trades, exp -0.467R, t -3.48, win 21%, PF 0.33, total -19.6R, maxDD -22.7R |
| opening_range | 15m | 54 trades, exp -0.070R, t -0.53, win 31%, PF 0.85, total -3.8R, maxDD -10.1R | 54 trades, exp -0.120R, t -0.90, win 30%, PF 0.76, total -6.5R, maxDD -12.0R | 15 trades, exp +0.339R, t +0.92, win 47%, PF 1.76, total +5.1R, maxDD -5.5R |
| vwap_reversion | 15m | 387 trades, exp -0.109R, t -1.67, win 27%, PF 0.81, total -42.2R, maxDD -44.2R | 391 trades, exp -0.165R, t -2.56, win 26%, PF 0.73, total -64.6R, maxDD -65.4R | 32 trades, exp -0.061R, t -0.26, win 28%, PF 0.89, total -2.0R, maxDD -9.2R |

**Walk-forward choosing among all 3328 strategy/timeframe/config combinations: 62 trades, exp -0.245R, t -1.51, win 27%, PF 0.64, total -15.2R, maxDD -22.1R.** 95% bootstrap CI of expectancy -0.544R to +0.086R; deflated Sharpe 0.00 (probability the edge is real after 3328 trials).

| Test window | Chosen | Train | Test |
|---|---|---|---|
| 2026-10-22 to 2026-11-05 | `{"strategy": "ema_pullback", "tf": 5, "entry_sessions": "all", "htf_minutes": "None", "adx_min": "None", "stop": "atr1.5", "risk_reward": "3.0", "vwap_filter": "False", "max_cost_to_risk": "None"}` | +0.27R x 126 | -5.8R x 40 |
| 2026-11-05 to 2026-11-19 | `{"strategy": "vwap_reversion", "tf": 15, "band_atr": "3.0", "stop_atr": "1.0", "adx_max": "25.0", "rsi": "70/30", "entry_sessions": "all", "max_hold_bars": "None"}` | +0.71R x 21 | -2.1R x 3 |
| 2026-11-19 to 2026-12-03 | `{"strategy": "vwap_reversion", "tf": 15, "band_atr": "2.5", "stop_atr": "1.0", "adx_max": "25.0", "rsi": "70/30", "entry_sessions": "all", "max_hold_bars": "None"}` | +0.99R x 20 | -2.9R x 3 |
| 2026-12-03 to 2026-12-17 | `{"strategy": "vwap_reversion", "tf": 5, "band_atr": "3.0", "stop_atr": "2.0", "adx_max": "25.0", "rsi": "70/30", "entry_sessions": "all", "max_hold_bars": "12"}` | +0.37R x 35 | -1.2R x 13 |
| 2026-12-17 to 2026-12-21 | `{"strategy": "ema_pullback", "tf": 3, "entry_sessions": "eu+us", "htf_minutes": "60", "adx_min": "None", "stop": "atr1.5", "risk_reward": "2.0", "vwap_filter": "False", "max_cost_to_risk": "None"}` | +0.35R x 45 | -3.2R x 3 |

Best full-sample configuration with 30+ trades (in-sample, optimistic): `{"strategy": "ema_pullback", "tf": 5, "entry_sessions": "us", "htf_minutes": "None", "adx_min": "None", "stop": "atr1.5", "risk_reward": "3.0", "vwap_filter": "False", "max_cost_to_risk": "None"}`: 44 trades, exp +0.563R, t +2.42, win 52%, PF 2.30, total +24.8R, maxDD -2.9R.

### NAS100

Data 2026-09-09 to 2026-12-21.

| Strategy | TF | Defaults, costs off | Defaults, costs on | Walk-forward out-of-sample |
|---|---|---|---|---|
| ema_pullback | 1m | 1761 trades, exp -0.130R, t -3.36, win 22%, PF 0.83, total -228.4R, maxDD -248.9R | 648 trades, exp -0.564R, t -9.23, win 18%, PF 0.47, total -365.8R, maxDD -367.0R | 81 trades, exp -0.329R, t -2.12, win 27%, PF 0.61, total -26.7R, maxDD -30.8R |
| opening_range | 1m | 61 trades, exp +0.047R, t +0.38, win 41%, PF 1.12, total +2.9R, maxDD -10.0R | 61 trades, exp -0.019R, t -0.15, win 39%, PF 0.96, total -1.2R, maxDD -13.4R | 24 trades, exp +0.171R, t +0.98, win 50%, PF 1.55, total +4.1R, maxDD -3.4R |
| vwap_reversion | 1m | 2842 trades, exp -0.091R, t -2.22, win 20%, PF 0.88, total -258.9R, maxDD -283.1R | 1274 trades, exp -0.307R, t -5.25, win 17%, PF 0.65, total -391.2R, maxDD -399.2R | 110 trades, exp -0.195R, t -1.19, win 20%, PF 0.74, total -21.4R, maxDD -39.8R |
| ema_pullback | 3m | 672 trades, exp -0.050R, t -0.74, win 23%, PF 0.93, total -33.6R, maxDD -76.3R | 706 trades, exp -0.357R, t -5.61, win 20%, PF 0.62, total -251.9R, maxDD -251.9R | 104 trades, exp +0.187R, t +1.10, win 35%, PF 1.27, total +19.5R, maxDD -11.9R |
| opening_range | 3m | 61 trades, exp +0.050R, t +0.40, win 41%, PF 1.13, total +3.1R, maxDD -9.8R | 61 trades, exp -0.016R, t -0.13, win 39%, PF 0.96, total -1.0R, maxDD -13.3R | 24 trades, exp +0.175R, t +1.00, win 50%, PF 1.57, total +4.2R, maxDD -3.4R |
| vwap_reversion | 3m | 1355 trades, exp -0.066R, t -1.40, win 25%, PF 0.90, total -90.0R, maxDD -117.4R | 1370 trades, exp -0.147R, t -3.14, win 24%, PF 0.80, total -201.7R, maxDD -215.6R | 340 trades, exp +0.054R, t +0.83, win 42%, PF 1.11, total +18.3R, maxDD -10.2R |
| ema_pullback | 5m | 391 trades, exp -0.094R, t -1.16, win 23%, PF 0.87, total -36.7R, maxDD -60.1R | 410 trades, exp -0.296R, t -3.76, win 21%, PF 0.66, total -121.4R, maxDD -127.8R | 33 trades, exp -0.179R, t -0.77, win 27%, PF 0.74, total -5.9R, maxDD -12.1R |
| opening_range | 5m | 61 trades, exp +0.047R, t +0.38, win 41%, PF 1.12, total +2.9R, maxDD -10.0R | 61 trades, exp -0.017R, t -0.13, win 39%, PF 0.96, total -1.0R, maxDD -13.3R | 24 trades, exp +0.174R, t +1.00, win 50%, PF 1.57, total +4.2R, maxDD -3.4R |
| vwap_reversion | 5m | 938 trades, exp -0.081R, t -1.59, win 27%, PF 0.87, total -75.6R, maxDD -109.0R | 948 trades, exp -0.140R, t -2.77, win 26%, PF 0.80, total -132.7R, maxDD -158.9R | 81 trades, exp -0.105R, t -0.91, win 37%, PF 0.79, total -8.5R, maxDD -15.7R |
| ema_pullback | 15m | 135 trades, exp -0.077R, t -0.56, win 23%, PF 0.89, total -10.4R, maxDD -27.8R | 138 trades, exp -0.112R, t -0.84, win 23%, PF 0.85, total -15.5R, maxDD -29.0R | 41 trades, exp -0.241R, t -1.61, win 27%, PF 0.56, total -9.9R, maxDD -12.7R |
| opening_range | 15m | 67 trades, exp -0.029R, t -0.24, win 37%, PF 0.93, total -1.9R, maxDD -14.6R | 67 trades, exp -0.090R, t -0.76, win 36%, PF 0.81, total -6.1R, maxDD -18.2R | 21 trades, exp +0.083R, t +0.42, win 43%, PF 1.24, total +1.7R, maxDD -3.2R |
| vwap_reversion | 15m | 351 trades, exp -0.096R, t -1.44, win 28%, PF 0.83, total -33.5R, maxDD -49.5R | 351 trades, exp -0.134R, t -2.03, win 27%, PF 0.78, total -47.2R, maxDD -56.1R | 23 trades, exp +0.018R, t +0.06, win 35%, PF 1.03, total +0.4R, maxDD -3.8R |

**Walk-forward choosing among all 3328 strategy/timeframe/config combinations: 178 trades, exp +0.015R, t +0.15, win 39%, PF 1.03, total +2.6R, maxDD -12.5R.** 95% bootstrap CI of expectancy -0.171R to +0.200R; deflated Sharpe 0.00 (probability the edge is real after 3328 trials).

| Test window | Chosen | Train | Test |
|---|---|---|---|
| 2026-10-22 to 2026-11-05 | `{"strategy": "ema_pullback", "tf": 15, "entry_sessions": "all", "htf_minutes": "None", "adx_min": "None", "stop": "atr1.5", "risk_reward": "1.5", "vwap_filter": "False", "max_cost_to_risk": "None"}` | +0.24R x 52 | -4.2R x 12 |
| 2026-11-05 to 2026-11-19 | `{"strategy": "vwap_reversion", "tf": 3, "band_atr": "2.0", "stop_atr": "1.5", "adx_max": "None", "rsi": "70/30", "entry_sessions": "all", "max_hold_bars": "12"}` | +0.07R x 325 | +0.4R x 121 |
| 2026-11-19 to 2026-12-03 | `{"strategy": "vwap_reversion", "tf": 15, "band_atr": "2.0", "stop_atr": "1.0", "adx_max": "25.0", "rsi": "70/30", "entry_sessions": "all", "max_hold_bars": "12"}` | +0.65R x 22 | -0.3R x 8 |
| 2026-12-03 to 2026-12-17 | `{"strategy": "ema_pullback", "tf": 3, "entry_sessions": "all", "htf_minutes": "60", "adx_min": "None", "stop": "atr1.0", "risk_reward": "3.0", "vwap_filter": "True", "max_cost_to_risk": "None"}` | +0.35R x 107 | +3.8R x 32 |
| 2026-12-17 to 2026-12-21 | `{"strategy": "ema_pullback", "tf": 5, "entry_sessions": "all", "htf_minutes": "60", "adx_min": "20.0", "stop": "atr1.5", "risk_reward": "2.0", "vwap_filter": "True", "max_cost_to_risk": "None"}` | +0.73R x 22 | +2.8R x 5 |

Best full-sample configuration with 30+ trades (in-sample, optimistic): `{"strategy": "opening_range", "tf": 3, "range_minutes": "30", "stop": "range", "risk_reward": "2.0", "htf_minutes": "60", "max_range_atr": "None"}`: 32 trades, exp +0.270R, t +1.71, win 62%, PF 2.07, total +8.7R, maxDD -3.0R.

### GER40

Data 2026-09-01 to 2026-12-21.

| Strategy | TF | Defaults, costs off | Defaults, costs on | Walk-forward out-of-sample |
|---|---|---|---|---|
| ema_pullback | 1m | 1418 trades, exp -0.121R, t -2.66, win 22%, PF 0.85, total -171.5R, maxDD -175.5R | 629 trades, exp -0.530R, t -8.07, win 19%, PF 0.50, total -333.1R, maxDD -333.1R | 67 trades, exp +0.182R, t +0.81, win 34%, PF 1.25, total +12.2R, maxDD -13.1R |
| opening_range | 1m | 79 trades, exp +0.096R, t +0.72, win 41%, PF 1.20, total +7.6R, maxDD -5.4R | 79 trades, exp +0.060R, t +0.45, win 39%, PF 1.12, total +4.8R, maxDD -6.2R | 47 trades, exp -0.027R, t -0.17, win 38%, PF 0.95, total -1.3R, maxDD -6.5R |
| vwap_reversion | 1m | 2940 trades, exp -0.080R, t -1.89, win 20%, PF 0.90, total -236.1R, maxDD -314.8R | 1544 trades, exp -0.238R, t -4.21, win 19%, PF 0.73, total -366.7R, maxDD -368.2R | 46 trades, exp -0.217R, t -1.17, win 30%, PF 0.69, total -10.0R, maxDD -12.3R |
| ema_pullback | 3m | 597 trades, exp -0.150R, t -1.96, win 20%, PF 0.81, total -89.6R, maxDD -131.8R | 574 trades, exp -0.514R, t -6.79, win 16%, PF 0.49, total -294.9R, maxDD -294.9R | 46 trades, exp -0.297R, t -1.44, win 24%, PF 0.62, total -13.6R, maxDD -17.0R |
| opening_range | 3m | 79 trades, exp +0.096R, t +0.72, win 41%, PF 1.20, total +7.6R, maxDD -5.4R | 79 trades, exp +0.060R, t +0.45, win 41%, PF 1.12, total +4.7R, maxDD -6.1R | 47 trades, exp -0.050R, t -0.31, win 38%, PF 0.91, total -2.3R, maxDD -6.5R |
| vwap_reversion | 3m | 1351 trades, exp -0.108R, t -2.22, win 24%, PF 0.85, total -145.6R, maxDD -172.5R | 1408 trades, exp -0.234R, t -4.93, win 22%, PF 0.71, total -330.1R, maxDD -336.2R | 99 trades, exp -0.188R, t -1.10, win 27%, PF 0.75, total -18.6R, maxDD -40.6R |
| ema_pullback | 5m | 384 trades, exp -0.118R, t -1.36, win 22%, PF 0.85, total -45.2R, maxDD -64.6R | 407 trades, exp -0.370R, t -4.33, win 21%, PF 0.62, total -150.6R, maxDD -166.4R | 41 trades, exp -0.204R, t -0.93, win 29%, PF 0.73, total -8.4R, maxDD -15.4R |
| opening_range | 5m | 79 trades, exp +0.096R, t +0.72, win 41%, PF 1.20, total +7.6R, maxDD -5.4R | 79 trades, exp +0.059R, t +0.44, win 39%, PF 1.12, total +4.7R, maxDD -6.2R | 47 trades, exp -0.056R, t -0.35, win 38%, PF 0.90, total -2.6R, maxDD -6.5R |
| vwap_reversion | 5m | 965 trades, exp -0.123R, t -2.45, win 26%, PF 0.82, total -118.7R, maxDD -146.4R | 974 trades, exp -0.201R, t -4.01, win 25%, PF 0.73, total -195.8R, maxDD -199.5R | 61 trades, exp -0.002R, t -0.01, win 38%, PF 1.00, total -0.1R, maxDD -14.3R |
| ema_pullback | 15m | 113 trades, exp -0.118R, t -0.81, win 22%, PF 0.84, total -13.4R, maxDD -19.7R | 121 trades, exp -0.324R, t -2.35, win 20%, PF 0.62, total -39.2R, maxDD -39.7R | 40 trades, exp -0.110R, t -0.53, win 32%, PF 0.83, total -4.4R, maxDD -7.6R |
| opening_range | 15m | 79 trades, exp +0.096R, t +0.72, win 41%, PF 1.20, total +7.6R, maxDD -5.1R | 79 trades, exp +0.061R, t +0.45, win 39%, PF 1.12, total +4.8R, maxDD -6.0R | 47 trades, exp +0.114R, t +0.69, win 45%, PF 1.25, total +5.4R, maxDD -5.8R |
| vwap_reversion | 15m | 369 trades, exp -0.120R, t -1.96, win 31%, PF 0.79, total -44.5R, maxDD -59.6R | 367 trades, exp -0.149R, t -2.39, win 31%, PF 0.75, total -54.6R, maxDD -70.0R | 92 trades, exp -0.186R, t -2.24, win 40%, PF 0.60, total -17.1R, maxDD -20.1R |

**Walk-forward choosing among all 3328 strategy/timeframe/config combinations: 36 trades, exp -0.082R, t -0.44, win 36%, PF 0.85, total -3.0R, maxDD -7.4R.** 95% bootstrap CI of expectancy -0.441R to +0.292R; deflated Sharpe 0.00 (probability the edge is real after 3328 trials).

| Test window | Chosen | Train | Test |
|---|---|---|---|
| 2026-10-14 to 2026-10-28 | `{"strategy": "ema_pullback", "tf": 3, "entry_sessions": "eu", "htf_minutes": "None", "adx_min": "20.0", "stop": "atr1.5", "risk_reward": "2.0", "vwap_filter": "False", "max_cost_to_risk": "None"}` | +0.46R x 21 | -2.0R x 2 |
| 2026-10-28 to 2026-11-11 | `{"strategy": "opening_range", "tf": 15, "range_minutes": "15", "stop": "range", "risk_reward": "2.0", "htf_minutes": "None", "max_range_atr": "4.0"}` | +0.37R x 28 | -1.0R x 9 |
| 2026-11-11 to 2026-11-25 | `{"strategy": "opening_range", "tf": 15, "range_minutes": "15", "stop": "range", "risk_reward": "1.5", "htf_minutes": "None", "max_range_atr": "None"}` | +0.24R x 29 | -1.7R x 10 |
| 2026-11-25 to 2026-12-09 | `{"strategy": "opening_range", "tf": 5, "range_minutes": "30", "stop": "range", "risk_reward": "3.0", "htf_minutes": "None", "max_range_atr": "None"}` | +0.43R x 29 | -1.4R x 10 |
| 2026-12-09 to 2026-12-21 | `{"strategy": "ema_pullback", "tf": 1, "entry_sessions": "us", "htf_minutes": "60", "adx_min": "None", "stop": "atr1.5", "risk_reward": "2.0", "vwap_filter": "True", "max_cost_to_risk": "None"}` | +0.44R x 24 | +3.1R x 5 |

Best full-sample configuration with 30+ trades (in-sample, optimistic): `{"strategy": "ema_pullback", "tf": 5, "entry_sessions": "eu", "htf_minutes": "60", "adx_min": "None", "stop": "pullback", "risk_reward": "1.5", "vwap_filter": "True", "max_cost_to_risk": "None"}`: 34 trades, exp +0.344R, t +1.65, win 59%, PF 1.77, total +11.7R, maxDD -3.4R.
