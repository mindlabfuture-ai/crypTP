"""Quantum watchlist tab: a fixed list of coins with post-quantum work live or planned for 2027, their price changes, and what Strategy A and AB say about each.
The readiness notes are hand-written from public sources (CHECKED = when they were last checked) and do NOT update by themselves: edit COINS when a chain ships or slips.
Every coin is scanned here on its own 4H candles, whatever its volume (the Strategy tabs skip coins under MINVOL). A coin without a MEXC perp uses spot prices and gets no strategy state.
Being on this list says nothing about expected returns. No orders, no Telegram."""
import json, threading, time, urllib.request
from datetime import datetime, timezone
import pandas as pd
import ab

CHECKED = "2026-12-26"
_NEWS = "https://bitpinas.com/cryptocurrency/blockchain-quantum-security-updates"
_SOL = "https://financefeeds.com/solana-targets-february-2027-for-quantum-safe-assets-and-consensus-on-mainnet/"
# symbol, status (live = some protection usable on mainnet, planned = dated for 2027, nodate = no mainnet date), target, note, source
COINS = [
    ("QRL", "live", "QRL 2.0: no date", "Quantum-safe signatures by default since 2018. Very thin trading.", "https://www.theqrl.org/2/"),
    ("ALGO", "live", "Rest by end of 2027", "Opt-in Falcon-1024 accounts since Aug 2026. Consensus not yet covered.", "https://algorand.co/blog/algorand-v5.0.0-is-here.-heres-what-it-means-for-you"),
    ("NEAR", "live", "Consensus by end of 2027", "Opt-in ML-DSA-65 keys since Jul 2026. Consensus and cross-chain signing not covered.", "https://www.near.org/blog/near-quantum-safe-roadmap"),
    ("TAO", "live", "Consensus by end of 2027", "20 block-producing keys switched Dec 2026. Reports conflict on user wallets; binding an address is reportedly irreversible.", "https://bsc.news/news/bittensor-tao-post-quantum-keys-mainnet"),
    ("CKB", "live", "-", "Opt-in SPHINCS+ lock. Usage unclear, small market.", "https://docs.nervos.org/docs/ckb-features/native-quantum-resistance"),
    ("SOL", "planned", "Feb 2027", "Signatures and first consensus protection; moved up from 31 Mar.", _SOL),
    ("SUI", "planned", "Q1 2027", "Opt-in accounts in Q1, vaults in H1.", _NEWS),
    ("XLM", "planned", "Q1 2027", "ML-DSA for all accounts; a later phase in Q2.", _NEWS),
    ("TRX", "planned", "Q1 2027", "Falcon-512 already on the Nile testnet.", _NEWS),
    ("TIA", "planned", "Late Q1 2027", "ML-DSA-65 for validators and accounts; old keys phased out by 2029.", _NEWS),
    ("XRP", "planned", "2027", "Some sources still say 2028.", _NEWS),
    ("XTZ", "planned", "2027", "Staged proposals, needs a governance vote.", _NEWS),
    ("ETH", "planned", "End of 2027", "Internal goal, not an approved network schedule.", _NEWS),
    ("STRK", "nodate", "Testnet Q1 2027", "Testnet only so far; depends on a governance vote.", _NEWS),
    ("BTC", "nodate", "No date", "Draft proposals only; more due by end of Jan 2027.", "https://www.tftc.io/iosco-quantum-risk-report-bitcoin-bip-360-post-quantum"),
    ("ZEC", "nodate", "No date", "Testnet rollout planned for Dec 2026.", _NEWS),
    ("BNB", "nodate", "No date", "Testnet stage.", _NEWS),
]
SPOT = {"QRL"}                                                # no MEXC perpetual
THIN = 2.0                                                    # $M of 24h volume under which the page warns
STATE = {"rows": [], "updated": None, "scanned": 0, "error": None, "scanning": False, "checked": CHECKED}


def spot_get(path):
    return json.load(urllib.request.urlopen("https://api.mexc.com/api/v3/" + path, timeout=30))


def spot_candles(coin, get_json=spot_get):
    """(closed 4H candles as t/o/h/l/c, last price, 24h volume in USDT) from MEXC spot."""
    now = time.time(); url = f"klines?symbol={coin}USDT&interval=4h&limit=500"; k = get_json(url)
    if k: end = int(k[0][0]) - 1; k = get_json(f"{url}&startTime={end - 500 * 14_400_000}&endTime={end}") + k     # max 500 candles (83 days) a request, so two pages for 90 days; MEXC ignores endTime without startTime
    d = get_json(f"ticker/24hr?symbol={coin}USDT")
    df = pd.DataFrame([[int(x[0]) // 1000] + [float(v) for v in x[1:5]] for x in k], columns=["t", "o", "h", "l", "c"])
    return df[df.t + 14400 <= now].reset_index(drop=True), float(d["lastPrice"]), float(d["quoteVolume"])


def change(df, price, days):
    """% change of `price` against the last 4H close at least `days` days before the last candle's close; None when the history is too short."""
    old = df[df.t <= df.t.iloc[-1] - days * 86400] if len(df) else df
    return round((price / float(old.c.iloc[-1]) - 1) * 100, 1) if len(old) else None


def strategy_a(r):
    if r["signal"]: return f"SIGNAL {r['signal']}"
    if r["armed"]: return f"armed {r['armed']}"
    return {"APPROACHING": "near a cross", "JUST CROSSED": "just crossed"}.get(r["group"], "none")


def strategy_ab(rows):
    for state, word in (("ORDER", "zone armed"), ("WAITING", "waiting")):
        sides = sorted({r["side"] for r in rows if r["state"] == state})
        if sides: return f"{word} {' + '.join(sides)}"
    return "none"


def build(coin, df, price, vol, analyze_a):
    row = dict(symbol=coin, price=price, vol24_m=round(vol / 1e6, 2), thin=vol / 1e6 < THIN, tested=coin in ab.COINS, spot=coin in SPOT, a=None, ab=None,
               d7=change(df, price, 7), d30=change(df, price, 30), d90=change(df, price, 90))
    if coin not in SPOT and len(df) >= 300:                   # same candles and minimum history as the Strategy tabs
        row["a"] = strategy_a(analyze_a(coin + "_USDT", vol, df))
        h4 = df.tail(ab.BARS).rename(columns={"o": "open", "h": "high", "l": "low", "c": "close"}).reset_index(drop=True); h4["ts"] = pd.to_datetime(h4.t, unit="s", utc=True)
        row["ab"] = strategy_ab(ab.analyze(coin + "_USDT", h4))
    return row


def scan(get, klines, analyze_a, spot=spot_candles):
    STATE["scanning"] = True
    try:
        tk = {x["symbol"]: x for x in get(f"{ab.BASE}/ticker")}; rows = []; failed = []
        for coin, status, target, note, src in COINS:
            row = dict(symbol=coin, price=None, vol24_m=None, thin=False, tested=coin in ab.COINS, spot=coin in SPOT, a=None, ab=None, d7=None, d30=None, d90=None)
            try:
                if coin in SPOT: df, price, vol = spot(coin)
                else: x = tk[coin + "_USDT"]; df, price, vol = klines(coin + "_USDT"), float(x["lastPrice"]), float(x["amount24"])
                row = build(coin, df, price, vol, analyze_a)
            except Exception: failed.append(coin)             # the coin stays on the list, without market data
            rows.append(row | dict(status=status, target=target, note=note, source=src)); time.sleep(0.12)
        STATE.update(rows=rows, scanned=len(rows) - len(failed), updated=datetime.now(timezone.utc).isoformat(timespec="seconds"), error=("no data for " + ", ".join(failed)) if failed else None)
    except Exception as e:
        STATE["error"] = str(e)
    finally:
        STATE["scanning"] = False


def start(get, klines, analyze_a, every_s):
    def loop():
        while True:
            scan(get, klines, analyze_a); time.sleep(every_s)
    threading.Thread(target=loop, daemon=True).start()
