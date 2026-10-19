# crossboard

Dashboard for the 4H "100/200 EMA cross, then pull back to the 20 EMA" rule on MEXC USDT perpetuals. Screening and paper-trading aid only; it places no orders.

A third page, **Sweep Reversal Ladder** (candidate D, `/screener-d`, JSON `/api/screener-d`), screens the same top-by-volume list with the candidate D rules (weekly sweep + CHoCH + 15m FVG ladder, 4H bias + 200 EMA slope; about +0.43R per trade on ~175 trades in one year of 25 coins, an upper estimate). Its logic lives in `candd.py`, a vendored copy of `cryptp/candd.py` (a test fails if the two differ: copy `cryptp/candd.py` over it after changing either). It reuses `TOP`, `MINVOL`, `REFRESH_MIN` and `DASHBOARD_TOKEN`; the first scan after a deploy takes about 40 seconds.

A fifth page, **Strategy AB** (`/ab`, JSON `/api/ab`), screens the same top-by-volume list (`AB_TOP`, default 150, `AB_MINVOL`) on 4H candles for the Strategy AB rule, long and short: a demand zone (confirmed 5/5 swing low plus a bullish FVG) armed by a close above the prior swing high, traded as a limit buy at the zone midpoint (stop below the zone, target the earlier swing high, at least 2.5R); shorts are the mirror (supply zone, close below the last swing low, limit sell). Order rows show the live limit order with the current funding rate and a 2x size hint for longs when funding is negative; Waiting rows are zones not yet armed. Backtest (25 coins, about one year, in sample): longs about +0.34R per trade, shorts about +0.41R, 32-35% win rate. Logic in `abcore.py`, a vendored copy of `cryptp/ab.py` (a test fails if they differ); a Telegram message is sent for each new armed order when Telegram is configured.

A fourth page, **Golden pin bar** (`/pinbar`, JSON `/api/pinbar`), screens the top perps by volume (`PIN_TOP`, default 150, `PIN_MINVOL`, default 2000000) plus the 25 backtest coins on 4H candles; only the 25 were backtested and the rest are flagged for a bearish pin bar inside the 50-61.8% retrace zone of a down-trend (short only; entry at the close, stop 0.1 ATR above the pin bar high, 3R target, 7-day cap). Backtest: 360 trades, +0.19R per trade with fees, +0.14R with 0.05% slippage per side, positive in 2020-22, 2023-24 and 2025-26, but chosen from 162 variants after the fact: a paper-trade candidate, not a proven edge. Logic in `pinbar.py` (mirrors `video-strategy-4-pinbar/bt_pinbar.py` in the project files); it sends a Telegram message for each new signal when Telegram is configured.

The swing tabs below are the **Trend Pullback Swing** rule (candidate A). Tabs: **Signals** (rule met on the last closed 4H candle), **Armed** (cross within 20 days and price at the 20 EMA, waiting for the 3-candle breakout), **About to cross** (100 EMA within 1% of the 200 and closing), **Just crossed** (last 20 days), **All**. Closed 4H candles only. Stock and commodity perps are skipped. Signals whose 5R target would be below zero are skipped.

## Run locally
```
cd crossboard
pip install -r requirements.txt
uvicorn app:app --port 8000
```
The first scan takes about a minute, then it refreshes every 15 minutes.

## Deploy on Railway
1. In Railway: New Project, Deploy from GitHub repo, pick `mindlabfuture-ai/cryptp`.
2. Open the new service, Settings, set **Root Directory** to `crossboard`. Railway finds `requirements.txt` and the `Procfile` (`uvicorn app:app --host 0.0.0.0 --port $PORT`).
3. Settings, Networking, **Generate Domain**.
4. Variables (optional): `DASHBOARD_TOKEN` (then open the page with `?token=...`), `TOP` (default 150 perps), `MINVOL` (default 2000000 USDT 24h volume), `REFRESH_MIN` (default 15), `INCLUDE_NONCRYPTO=1`.
5. Open the generated URL. Health check path: `/healthz`.

Note: MEXC public data is read without keys. If Railway's region is blocked by MEXC, the page shows the error in the header line; redeploy in another region.

Basis: backtest +0.29R per trade over 4 years on 25 tokens, fees included; weak years exist. Not advice.

## Telegram alerts (BotFather)
1. In Telegram open **@BotFather**, send `/newbot`, pick a name and a username ending in `bot`. Copy the **bot token** it gives you.
2. Open your new bot and press **Start** (send it any message). For a group, add the bot to the group and send a message there.
3. Get your **chat id**: open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and read `message.chat.id` (a group id starts with `-`). Or message **@userinfobot**.
4. In Railway, open the crossboard service, Variables, and add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` (do not paste the token anywhere else). Optional: `ALERT_ARMED=1` to also alert new armed setups. Watchlist messages (tokens within `WATCH_HOURS`, default 24, of a cross, or that crossed in the last day) are on by default; set `ALERT_WATCH=0` to turn them off.
5. After Railway redeploys, open `/api/telegram-test` on the dashboard URL (add `?token=...` if you set `DASHBOARD_TOKEN`). You should get a test message.

Alerts: one message per new signal on a closed 4H candle (price, stop/invalidation, 5R target, TradingView link). The first scan after each restart only records what exists and sends nothing, so restarts don't spam you.

## Day-trade tab (1H)
`/daytrade` (link at the top of both pages) shows the 1H "break + RSI extreme + confirmation" rule from `grade1-strategy/daytrade/`: a 1H close beyond the prior 7-day high/low within 6 candles, RSI(14) beyond 70/30 on 1H and 4H (65/35 on the previous daily), and at least 2 of 3 of MACD histogram, KDJ J and Bollinger confirming. It is traded **with** the break: entry next 1H open, stop 1.0 ATR, 3R target, close after 48 hours. Backtest, 25 tokens, about 3 years, fees included: +0.17R per trade, +0.12R with 0.05% slippage per side, +0.07R at 0.1%. Modest, a 1 to 2 day hold, paper-trade first.
Tabs: Signals, Setups (extreme RSI but fewer than 2 confirmations), Recent signals (72h, re-derived and settled with the backtest rules), All scanned. API: `/api/daytrade`. Telegram: one message per new 1H signal (the first scan after a restart sends nothing); `ALERT_DAY=0` turns it off. Env: `DAY_TOP` (default 60 perps by volume), `DAY_MINVOL` (default 5000000). No new Railway setup is needed; it runs in the same service.

## Trading monitor link
`/trades` just redirects to the tradebot worker's live monitor page (`TRADEBOT_URL`, `TRADEBOT_TOKEN`); crossboard only screens the watchlist. Trades, Brainer decisions, news state and risk limits are all on the worker page (`docs/TRADEBOT.md`).
