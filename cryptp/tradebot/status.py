"""status.json: a read-only snapshot of the agent for dashboards (written after every cycle), and a tiny HTTP server that serves it.

The crossboard dashboard runs in a different Railway service, so it reads this over HTTP (`/api/trades`) instead of sharing files."""
from __future__ import annotations

import csv
import json
import os
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .model import SWING
from .state import State

STRAT = {"swing": "Trend Pullback Swing", "ladder": "Sweep Reversal Ladder", "ab": "Strategy AB"}


def ab_report(f: Path) -> dict | None:
    """Strategy AB reporting: closed trades, R per unit of risk and R after the funding sizing rule; split by side, and longs by the funding sign at entry."""
    if not f.exists():
        return None
    rows = list(csv.DictReader(f.open()))
    def agg(rs):
        r = [float(x["r"]) for x in rs]
        return dict(trades=len(r), win_pct=round(100 * sum(v > 0 for v in r) / len(r), 1) if r else None, avg_r=round(sum(r) / len(r), 3) if r else None,
                    total_r=round(sum(r), 2), sized_r=round(sum(float(x["r"]) * float(x["size_mult"]) for x in rs), 2))
    longs = [x for x in rows if x["side"] == "long"]
    neg = [x for x in longs if x["funding"] != "" and float(x["funding"]) < 0]
    other = [x for x in longs if x["funding"] != "" and float(x["funding"]) >= 0]
    unknown = [x for x in longs if x["funding"] == ""]
    return dict(all=agg(rows), long=agg(longs), short=agg([x for x in rows if x["side"] == "short"]),
                funding_negative=agg(neg), funding_other=agg(other), funding_unknown=agg(unknown),
                recent=rows[-20:][::-1])


def build_status(st: State, marks: dict[str, float], mode: str, symbols: list[str]) -> dict:
    opened = []
    for p in st.positions:
        if not p.active:
            continue
        row = dict(strategy=p.strategy, name=STRAT[p.strategy], coin=p.coin, side="long" if p.side > 0 else "short", status=p.status,
                   entry=p.entry, planned_entry=p.ref_price, stop=p.stop, target=p.target, risk_pct=p.risk_pct, opened_at=p.opened_at,
                   created=p.created, mark=marks.get(p.coin), r_now=None, filled=None)
        if p.entry and p.coin in marks and abs(p.entry - (p.stop0 if p.stop0 is not None else p.stop)) > 0:
            row["r_now"] = round((marks[p.coin] - p.entry) * p.side / abs(p.entry - (p.stop0 if p.stop0 is not None else p.stop)), 2)
        if p.strategy != SWING:
            row["filled"] = round(sum(w for w, f in zip(p.weights, p.filled) if f), 2)
            row["levels"] = p.levels
        opened.append(row)
    closed, f = [], st.dir / "trades.csv"
    if f.exists():
        closed = list(csv.DictReader(f.open()))
    rs = {}
    for name in ("swing", "ladder", "ab", "all"):
        r = [float(x["r"]) for x in closed if name == "all" or x["strategy"] == name]
        rs[name] = dict(trades=len(r), win_pct=round(100 * sum(v > 0 for v in r) / len(r), 1) if r else None,
                        avg_r=round(sum(r) / len(r), 3) if r else None, total_r=round(sum(r), 2))
    ab = ab_report(st.dir / "ab_trades.csv")
    return dict(ab=ab, updated=datetime.now(timezone.utc).isoformat(timespec="seconds"), mode=mode, symbols=len(symbols), equity=round(st.equity, 2),
                start_equity=round(st.start_equity, 2), day_pnl=round(st.day_pnl, 2), day_entries=st.day_entries, cum_r=round(st.cum_r, 2), peak_r=round(st.peak_r, 2),
                halt=st.halt or None, watchlist=list(symbols), open=opened, stats=rs, recent=closed[-30:][::-1])


def write_status(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def make_handler(status_file: Path, token: str, dash=None, extras: dict | None = None):
    """`dash`, if given, is a callable returning (html, json_dict) for the live dashboard served at / and /api/dashboard."""
    class H(BaseHTTPRequestHandler):
        def _send(self, code: int, body: dict) -> None:
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _html(self, code: int, text: str) -> None:
            raw = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            u = urlparse(self.path)
            sf, dh = status_file, dash
            for name, (xs, xd) in (extras or {}).items():           # a companion instance is served under /<name>/
                if u.path == f"/{name}" or u.path.startswith(f"/{name}/"):
                    sf, dh = xs, xd
                    u = u._replace(path=u.path[len(name) + 1:] or "/")
                    break
            if u.path == "/healthz":
                return self._send(200, {"ok": True})
            if dh and u.path in ("/", "/api/dashboard"):
                if token and parse_qs(u.query).get("token", [""])[0] != token:
                    return self._html(401, "token required: open /?token=...") if u.path == "/" else self._send(401, {"error": "token required"})
                try:
                    page, data = dh()
                except Exception as e:
                    return self._send(500, {"error": f"{type(e).__name__}: {str(e)[:120]}"})
                return self._html(200, page) if u.path == "/" else self._send(200, data)
            if u.path == "/api/trades":
                if token and parse_qs(u.query).get("token", [""])[0] != token:
                    return self._send(401, {"error": "token required"})
                if not sf.exists():
                    return self._send(503, {"error": "no cycle has finished yet"})
                return self._send(200, json.loads(sf.read_text()))
            self._send(404, {"error": "not found"})

        def log_message(self, *a):
            pass
    return H


def serve(status_file: Path, port: int, token: str = "", dash=None, extras: dict | None = None) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("0.0.0.0", port), make_handler(status_file, token, dash, extras))
    import threading
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
