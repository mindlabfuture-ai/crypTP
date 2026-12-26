# Strategy A (Trend Pullback Swing) retest

Status: **FROZEN 2026-12-26, before any Strategy A result was computed on this data.** Requested by the owner after the AB retest.

Documented claim (`docs/TRADEBOT.md`): +0.27R per trade, 28.5% wins, 1,483 trades, 25 coins, 2022-09 to 2026-10. The original script is not in this repo.

## Data
The 560 Binance spot USDT histories of the AB retest. **Judged: every trade except those of the 25 documented coins from 2022-09-01 on**, i.e. all coins before
that date and the other coins after it. The excluded trades are used only to check the claim.

## Rules (`cryptp/tradebot/signals.py` and `sim.py`, unchanged)
- **Original rule (main test; the documented one):** 4H EMA 100/200 cross within 120 candles; pullback to within 0.25 ATR of the 20 EMA in the last 8; close beyond the prior
  3 highs/lows; enter at the next 4H open; stop = 5-candle extreme -/+ 0.3 ATR; target 5R; close after 144 candles. Long and short.
- **Aggressive paper version (`strategy-a.yaml`, judged separately):** cross within 240, pullback within 12 candles and 0.5 ATR, 2-candle breakout, 3R. Never backtested before.
- One position per coin, at most 25 open (the paper instance's limit), $2M average daily volume. The 25-entries-per-day cap, leverage and fixed 5 USDT size are not
  simulated; equity figures use 1% risk.

## Costs
As in the other retests: fee 0.055% per side, 10 bps slippage on entry, stop and time exits, funding 0.01% per 8h charged to both sides. Trades can last 24 days, so
funding matters; reported beside it: longs pay and shorts receive funding, the bot's costs (0.03%, 5 bps, no funding), and zero costs.

## Criteria (each version judged alone; ALL must hold)
>= 200 trades; month bootstrap 99% > 0; PF >= 1.15; max drawdown < 25%; > 0 before and after 2022-09-01; longs and shorts > 0; > 0 without the top five coins; above the
95th percentile of 200 random-entry runs (same coin, month, side, stop distance and target).

A pass allows continued paper trading only. A fail means the documented edge should not be relied on. No retuning on this data.
