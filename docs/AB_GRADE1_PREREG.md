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
