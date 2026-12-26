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

---
# RESULT (single frozen run, 2026-12-26)

Status: **FAIL as a general edge, for both versions. The documented claim itself reproduces on its own coins.** Original: 5 of 8 criteria missed; aggressive: 4 of 8.
Separate code recomputed all 14,607 judged trades: 0 mismatches. Signals and exits equal the bot's in the tests.

| Full costs unless stated | Trades | Win % | Avg R | SE | PF |
|---|---|---|---|---|---|
| **Claim check:** original rule, 23 of the 25 documented coins, 2022-09 on, bot costs | 1,463 | 30.1 | **+0.304** | 0.058 | 1.43 |
| ... full costs | 1,457 | 29.9 | +0.221 | 0.057 | 1.30 |
| **Judged, original** | 6,443 | 27.3 | **+0.076** | 0.025 | 1.10 |
| ... shorts receive funding / bot costs / zero costs | | | +0.111 / +0.119 / +0.142 | | |
| ... documented coins before 2022-09 | 450 | 31.6 | +0.314 | 0.105 | 1.44 |
| ... other coins before 2022-09 | 2,002 | 29.4 | +0.197 | 0.047 | 1.28 |
| ... **other coins from 2022-09** | 3,991 | 25.7 | **-0.011** | 0.031 | 0.99 |
| **Judged, aggressive** | 8,164 | 31.7 | **+0.054** | 0.018 | 1.08 |
| ... before / from 2022-09 | 3,485 / 4,679 | | +0.112 / +0.011 | | |

| Criterion | Original | Aggressive |
|---|---|---|
| >= 200 trades | pass | pass |
| Bootstrap 99% > 0 (5-95% range) | **FAIL** (-0.008 to +0.163) | **FAIL** (-0.001 to +0.111) |
| PF >= 1.15 | **FAIL** (1.10) | **FAIL** (1.08) |
| Max DD < 25% at 1% risk | **FAIL** (-96%) | **FAIL** (-89%) |
| Before and after 2022-09 > 0 | **FAIL** | pass |
| Longs and shorts > 0 | pass (+0.064 / +0.088) | pass (+0.063 / +0.044) |
| Without top five coins > 0 | pass (+0.059) | pass (+0.042) |
| Random entry p95 | **FAIL**, but see below | **FAIL**, but see below |

**The random-entry criterion was unfair here and should be ignored.** It places random trades anywhere in the signal's month and in the signal's direction, so many start
before the move that caused the signal. Checked after the run (original rule): random entries 0-15 days before the signal average +0.831R, 0-15 days after it
+0.033R; the signal itself +0.076R. The verdict does not depend on this criterion.

The drawdown is large because up to 25 correlated trades are open at 1% risk each. At the bot's 0.2% risk it is -42% (original) and -34% (aggressive).

Reading:
- Unlike Grade 1 and AB, Strategy A is not refuted: positive on longs, shorts and most years to 2021, and strong on the documented coins in both periods.
- But the edge vanished on the other coins from 2022-09, and the documented coins were picked with today's knowledge of which coins stayed popular. Trades in coins with >= $10M
  volume at the time averaged only +0.065R (SE 0.040), so "large and liquid" alone does not reproduce it.
- The aggressive settings have a lower average than the original on every group shown except other coins from 2022-09, where both are near zero.
- The paper bot scans about 150 coins, which is closer to the judged pool than to the documented 25.
