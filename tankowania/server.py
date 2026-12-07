"""Serwer aplikacji Tankowania (tylko biblioteka standardowa). Dane: SQLite w /data, kopia dla innych
aplikacji w /share/tankowania/tankowania.json."""
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import calc

DB = os.environ.get("DB_PATH", "/data/tankowania.sqlite")
EXPORT = Path(os.environ.get("EXPORT_PATH", "/share/tankowania/tankowania.json"))
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")      # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"
SETTINGS = {"vehicle": "Moje auto", "tank": 50.0, "fuel": "LPG", "station": "Orlen"}


@contextmanager
def conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
        date TEXT NOT NULL, odometer INTEGER, liters REAL, total REAL NOT NULL, fuel TEXT, full INTEGER, note TEXT)""")
    c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def load():
    with conn() as c:
        entries = [dict(r) for r in c.execute("SELECT * FROM entries")]
        settings = {**SETTINGS, **{r["key"]: json.loads(r["value"]) for r in c.execute("SELECT * FROM settings")}}
    return entries, settings


def data():
    entries, settings = load()
    return {"settings": settings, **calc.report(entries, float(settings["tank"]))}


def export():
    entries, _ = load()
    try:
        EXPORT.parent.mkdir(parents=True, exist_ok=True)
        tmp = EXPORT.with_suffix(".tmp")
        tmp.write_text(json.dumps({"entries": entries}, ensure_ascii=False))
        tmp.replace(EXPORT)
    except OSError as e:
        print(f"Nie zapisano kopii {EXPORT}: {e}")


def number(v, name):
    try:
        n = float(str(v).replace(",", ".").replace(" ", ""))
    except ValueError:
        raise ValueError(f"Podaj: {name}.")
    if not 0 < n < 10_000_000:
        raise ValueError(f"Podaj: {name}.")
    return n


def save(body):
    kind = body.get("kind")
    if kind not in ("fuel", "expense"):
        raise ValueError("Nieznany rodzaj wpisu.")
    when = datetime.fromisoformat(str(body.get("date"))).strftime("%Y-%m-%dT%H:%M")
    total = round(number(body.get("total"), "koszt"), 2)
    eid = body.get("id")
    odometer = body.get("odometer")
    odometer = int(number(odometer, "licznik")) if kind == "fuel" or odometer else None
    liters = round(number(body.get("liters"), "litry"), 3) if kind == "fuel" else None
    note = str(body.get("note") or "")[:100]
    row = [kind, when, odometer, liters, total, str(body.get("fuel") or "")[:20] if kind == "fuel" else None,
           int(bool(body.get("full"))) if kind == "fuel" else None, note]
    with conn() as c:
        if kind == "fuel":
            others = "SELECT odometer FROM entries WHERE kind='fuel' AND id IS NOT ? AND date"
            prev = c.execute(others + " < ? ORDER BY date DESC LIMIT 1", [eid, when]).fetchone()
            nxt = c.execute(others + " > ? ORDER BY date LIMIT 1", [eid, when]).fetchone()
            if prev and odometer <= prev[0]:
                raise ValueError(f"Licznik musi być większy niż {prev[0]} km.")
            if nxt and odometer >= nxt[0]:
                raise ValueError(f"Licznik musi być mniejszy niż {nxt[0]} km (późniejsze tankowanie).")
        if eid:
            c.execute("UPDATE entries SET kind=?, date=?, odometer=?, liters=?, total=?, fuel=?, full=?, note=? "
                      "WHERE id=?", [*row, int(eid)])
        else:
            c.execute("INSERT INTO entries (kind, date, odometer, liters, total, fuel, full, note) "
                      "VALUES (?,?,?,?,?,?,?,?)", row)


def delete(body):
    with conn() as c:
        c.execute("DELETE FROM entries WHERE id=?", [int(body["id"])])


def settings(body):
    values = {k: str(body.get(k) or SETTINGS[k])[:40] for k in ("vehicle", "fuel", "station")}
    values["tank"] = number(body.get("tank"), "pojemność baku")
    with conn() as c:
        c.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", [(k, json.dumps(v)) for k, v in values.items()])


ACTIONS = {"/api/save": save, "/api/delete": delete, "/api/settings": settings}


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, mime="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def allowed(self):
        if self.client_address[0] == ALLOW:
            return True
        self.send(403, {"error": "forbidden"})
        return False

    def do_GET(self):
        if not self.allowed():
            return
        path = self.path.split("?")[0]
        if path.endswith("/api/data"):
            self.send(200, data())
        elif path.endswith("/"):
            self.send(200, WEB.read_bytes(), "text/html")
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        action = ACTIONS.get(self.path.replace("//", "/"))
        size = int(self.headers.get("Content-Length") or 0)
        # tylko JSON: zwykły formularz z obcej strony nie przejdzie
        if not action or size > 10_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        try:
            action(json.loads(self.rfile.read(size)))
        except (ValueError, KeyError, TypeError) as e:
            return self.send(400, {"error": str(e)})
        export()
        self.send(200, data())

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    export()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
