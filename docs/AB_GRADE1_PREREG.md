# Strategy AB with the Grade 1 filters

Status: **FROZEN 2026-12-26, before any AB result was computed on this data.** Requested by the owner ("apply the filters on strategy A or AB").

## Why AB and not A
AB already trades a 4H zone with a fair value gap after a structure break, so the Grade 1 zone checks map onto it. Strategy A is a moving-average
pullback with no zone or gap; most of the filters have nothing to attach to.

## Data
560 Binance spot USDT histories (4H and 15m): the 281 + 273 coins of the Grade 1 tests and BTC, ETH, BNB, XRP, ADA, SOL. AB was tuned on 25 coins over
about one year ending 2026-10. **Judged period: orders placed before 2025-09-01**, which AB has not been tuned on. Later orders are reported only.
The coins are not new to the Grade 1 filters, but the AB trades are.

## Rules
**AB baseline** (`cryptp/ab.py` and `strategy-ab.yaml`, long and short): zone candle = confirmed 5/5 swing low with a bullish FVG within 3 bars; armed by a 4H
close above the last swing high before it; limit at the zone midpoint for 20 bars; stop 0.1 ATR below the zone; target = nearest earlier swing high at
least 2.5R away; stop to entry after +1R; 100-bar cap; at most 10 open or pending, one per coin; $2M average daily volume.

**Filters, all evaluated on closed 4H candles when the order is placed** (gap = the lowest qualifying FVG at the zone; candles 1, 2, 3):
1. Inducement: a small pullback low (2 bars each side) has been confirmed above the zone. The order is placed only then; void if the limit was already hit.
2. Discount: the limit is at or below 50% of the range from the zone low to the highest high since. (Expected to be nearly always true.)
3. Strong move: body of candle 2 >= 1.0 ATR(14).
4. Order block: candle 1 closed against the trade direction.
5. EMA 200 within 0.5 ATR of the zone.

**Main test: AB + filters 1-4 (the Grade 1 v2 set).** Each filter alone, filter 5 included, is reported only. The 15m confirmation is not applied: it would
replace AB's limit entry, not filter it. The funding boost and streak sizing are left out: they change size, not entries.

## Fills and costs
- A resting limit fills as soon as a 15m candle trades through it. **The paper bot instead cancels the order when that candle closes beyond the zone**
  (`cryptp/tradebot/sim.py`), which removes losers a real order would have taken. The bot's rule is reported beside the honest one.
- Stop first if a candle holds stop and target; no target on the fill candle; breakeven acts from the next candle.
- Fee 0.055% per side, 10 bps slippage on stop and time exits, funding 0.01% per 8h charged to both sides. Reported: zero costs, and the bot's costs
  (0.03%, 5 bps, no funding). 1% risk per trade for the equity figures. Leverage and daily-loss limits are not simulated.

## Criteria (judged period; the baseline and the main test are each judged; ALL must hold)
>= 200 trades; month bootstrap 99% > 0; PF >= 1.15; max drawdown < 25%; > 0 before and after 2022-06-01; longs and shorts > 0; > 0 without the top five coins;
above the 95th percentile of 200 random-entry runs (same coin, month, side, stop distance, target in R and breakeven rule). For the main test also:
higher avg R than the baseline.

A pass allows forward paper trading only. A fail means no retuning of the filters on this data.

---
# RESULT (single frozen run, 2026-12-26)

Status: **FAIL for the AB baseline (7 of 8 criteria missed) and for AB + Grade 1 filters (8 of 9 missed).** Separate code recomputed all 3,456 judged
trades: 0 mismatches. Orders equal `cryptp/ab.py` bar by bar and exits equal `cryptp/tradebot/sim.py` in the tests.

| 560 coins, orders before 2025-09-01 | Trades | Win % | Avg R | SE | PF | Max DD (1% risk) |
|---|---|---|---|---|---|---|
| **AB baseline** | 2,321 | 15.0 | **-0.141** | 0.031 | 0.77 | -97.4% |
| **AB + Grade 1 filters (1-4)** | 1,135 | 14.9 | **-0.162** | 0.045 | 0.75 | -86.2% |
| + inducement | 1,677 | 15.8 | -0.085 | 0.039 | 0.86 | -81.0% |
| + discount (changes nothing) | 2,321 | 15.0 | -0.141 | 0.031 | 0.77 | -97.4% |
| + strong move | 1,919 | 15.1 | -0.140 | 0.035 | 0.77 | -94.9% |
| + order block | 1,965 | 15.6 | -0.115 | 0.036 | 0.81 | -93.0% |
| + EMA 200 | 1,583 | 17.7 | -0.079 | 0.037 | 0.87 | -79.2% |
| AB, zero costs | 2,321 | 15.0 | -0.031 | 0.031 | 0.94 | -72.9% |
| AB + filters, zero costs | 1,135 | 14.9 | -0.051 | 0.045 | 0.90 | -52.3% |
| AB, bot costs and bot fill rule | 2,165 | 16.0 | -0.015 | 0.033 | 0.97 | -62.2% |

Win % counts breakeven exits as losses. Baseline / filtered: before 2022-06 -0.136 / -0.165, after -0.146 / -0.161; longs -0.100 / -0.116, shorts -0.188 /
-0.220; without the top five coins -0.173 / -0.203; bootstrap 5-95% -0.199..-0.080 / -0.235..-0.084; random entries median -0.100 / -0.133, p95 -0.046 /
-0.056. Only ">= 200 trades" passed.

# Why the documented AB backtest looked profitable (check made after the run)
`docs/TRADEBOT.md` reports about +0.34R (longs) and +0.41R (shorts) on 25 coins over about one year, +0.40R with breakeven. On the 23 of those coins that
are in this data, 2025-10 to mid-2026-10, bot costs, breakeven on, one position per coin:

| Fill rule | Trades | Avg R |
|---|---|---|
| Honest: a resting limit fills when price reaches it | 510 | **-0.070** |
| Paper bot: cancelled if that 15m candle closes beyond the zone | 497 | -0.043 |
| **Cancelled if that 4H candle closes beyond the zone** | 408 | **+0.184** (longs +0.280, shorts +0.111) |

`cryptp/ab.py` marks such a 4H candle "dead" before it checks for a fill. A backtest built on that logic never counts the trades that fill and fail within
one 4H candle: 133 setups here, averaging -1.12R. This uses the candle's close to decide a fill that happened before it: look-ahead. **It is the likely main
reason for the documented edge, not a proven one:** the original backtest script is not in this repo, and the rest of the gap (MEXC perps vs Binance
spot, two missing coins, other details) is unexplained.

Reading:
- AB has no edge here before or after the filters. The documented +0.34R to +0.41R should not be relied on.
- The paper bot's own fill rule in `sim.py` has a milder form of the same problem, so AB paper results are somewhat too good.
- Inducement and EMA 200 lose less than the baseline but still lose; they are not leads.
