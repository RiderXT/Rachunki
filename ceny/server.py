"""Serwer aplikacji Ceny karmy (tylko biblioteka standardowa). Dane: SQLite w /data.

Śledzi ceny wariantów karmy (różne wielkości paczek), wybiera najtańszy koszyk na miesięczną ilość
i wysyła powiadomienie, gdy koszt za kilogram spada wyraźnie poniżej typowego."""
import json
import os
import re
import sqlite3
import statistics
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import notify
import optimizer
import prices

DB = os.environ.get("DB_PATH", "/data/ceny.sqlite")
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")        # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"
SETTINGS = {"monthly_kg": 12.0, "use_abo": False, "ship_cost": 0.0, "free_from": 0.0, "over_pct": 25,
            "threshold_pct": 5, "interval_h": 6, "notify": "", "typical": 0.0}
LOCK = threading.Lock()                                    # sprawdzanie i alerty nie mogą się nakładać
KEEP_DAYS = 365
STALE_DAYS = 3


@contextmanager
def conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS variants (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        url TEXT, source TEXT NOT NULL DEFAULT 'zooplus', count INTEGER NOT NULL, can_g INTEGER NOT NULL,
        active INTEGER NOT NULL DEFAULT 1, checked TEXT, error TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS prices (id INTEGER PRIMARY KEY AUTOINCREMENT, variant_id INTEGER NOT NULL,
        ts TEXT NOT NULL, price REAL NOT NULL, abo REAL)""")
    c.execute("CREATE INDEX IF NOT EXISTS prices_v ON prices (variant_id, ts)")
    c.execute("""CREATE TABLE IF NOT EXISTS sources (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        url TEXT NOT NULL, match TEXT NOT NULL, checked TEXT, error TEXT)""")
    if "source_id" not in [r[1] for r in c.execute("PRAGMA table_info(variants)")]:
        c.execute("ALTER TABLE variants ADD COLUMN source_id INTEGER")
    c.execute("""CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL,
        per_kg REAL NOT NULL, total REAL NOT NULL, grams INTEGER NOT NULL, basket TEXT NOT NULL)""")
    c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def now():
    return datetime.now().replace(microsecond=0)


def load_settings(c):
    values = dict(SETTINGS)
    for r in c.execute("SELECT * FROM settings"):
        if r["key"] in SETTINGS:
            values[r["key"]] = json.loads(r["value"])
    return values


def save_settings(body):
    with conn() as c:
        for key, default in SETTINGS.items():
            if key not in body:
                continue
            value = body[key]
            if isinstance(default, bool):
                value = bool(value)
            elif isinstance(default, (int, float)):
                try:
                    value = float(value)
                except (TypeError, ValueError):
                    raise ValueError(f"Niepoprawna wartość: {key}")
                if value < 0 or (key == "monthly_kg" and value <= 0):
                    raise ValueError(f"Niepoprawna wartość: {key}")
            else:
                value = str(value)
            c.execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                      [key, json.dumps(value)])


def latest(c, variant_id):
    return c.execute("SELECT * FROM prices WHERE variant_id=? ORDER BY ts DESC, id DESC LIMIT 1", [variant_id]).fetchone()


def packs(c, settings):
    """Warianty z aktualną ceną jako wejście dla optymalizatora."""
    out = []
    for v in c.execute("SELECT * FROM variants WHERE active=1 ORDER BY id"):
        p = latest(c, v["id"])
        if not p:
            continue
        if v["source"] == "auto" and datetime.fromisoformat(p["ts"]) < now() - timedelta(days=STALE_DAYS):
            continue                                       # oferta zniknęła z listy sklepu - nie liczymy starej ceny
        price = p["abo"] if settings["use_abo"] and p["abo"] else p["price"]
        out.append({"id": v["id"], "name": v["name"], "grams": v["count"] * v["can_g"], "price": price})
    return out


def basket(c, settings):
    return optimizer.best_basket(packs(c, settings), settings["monthly_kg"] * 1000, settings["over_pct"] / 100,
                                 settings["ship_cost"], settings["free_from"] or None)


def typical(c, settings):
    """Typowy koszt za kg: ręcznie wpisany albo mediana z ostatnich 60 dni (od 5 pomiarów)."""
    if settings["typical"] > 0:
        return settings["typical"], "ręcznie"
    since = (now() - timedelta(days=60)).isoformat(sep=" ")
    values = [r[0] for r in c.execute("SELECT per_kg FROM snapshots WHERE ts>=? ORDER BY ts", [since])]
    if len(values) < 5:
        return None, f"zbieram historię ({len(values)}/5)"
    return round(statistics.median(values), 2), "mediana 60 dni"


def check_variant(c, v):
    """Odczytuje cenę jednego wariantu ze strony sklepu."""
    try:
        parsed = prices.parse(prices.fetch(v["url"]))
        if parsed["price"] is None:
            raise ValueError("Nie znalazłem ceny na stronie.")
        c.execute("INSERT INTO prices (variant_id, ts, price, abo) VALUES (?,?,?,?)",
                  [v["id"], now().isoformat(sep=" "), parsed["price"], parsed["abo"]])
        c.execute("UPDATE variants SET checked=?, error=NULL WHERE id=?", [now().isoformat(sep=" "), v["id"]])
    except ValueError as e:
        c.execute("UPDATE variants SET checked=?, error=? WHERE id=?", [now().isoformat(sep=" "), str(e), v["id"]])


def snapshot_and_alert(c, settings, sender=notify.send, at=None):
    """Zapisuje najlepszy koszyk w historii i wysyła powiadomienie, gdy jest wyraźnie taniej niż zwykle."""
    at = at or now()
    best = basket(c, settings)
    if not best:
        return None
    last = c.execute("SELECT * FROM snapshots ORDER BY ts DESC, id DESC LIMIT 1").fetchone()
    if not last or abs(last["per_kg"] - best["per_kg"]) > 0.004 or \
            datetime.fromisoformat(last["ts"]) < at - timedelta(hours=20):
        c.execute("INSERT INTO snapshots (ts, per_kg, total, grams, basket) VALUES (?,?,?,?,?)",
                  [at.isoformat(sep=" "), best["per_kg"], best["total"], best["grams"], json.dumps(best["items"])])
    usual, _ = typical(c, settings)
    if not usual or not settings["notify"] or not 8 <= at.hour < 21:
        return best
    if best["per_kg"] > usual * (1 - settings["threshold_pct"] / 100):
        return best
    key = f"alert:{best['per_kg']:.2f}"
    done = c.execute("SELECT value FROM settings WHERE key='last_alert'").fetchone()
    if done:
        prev = json.loads(done["value"])
        if prev["per_kg"] <= best["per_kg"] + 0.004 and datetime.fromisoformat(prev["ts"]) > at - timedelta(days=7):
            return best
    saved = round((1 - best["per_kg"] / usual) * 100)
    parts = ", ".join(f"{i['count']}× {i['name']}" for i in best["items"])
    text = (f"Koszyk na {best['grams'] / 1000:g} kg: {best['total']:.2f} zł ({best['per_kg']:.2f} zł/kg), "
            f"{saved}% poniżej typowej ceny {usual:.2f} zł/kg. {parts}.")
    try:
        sender(settings["notify"], text)
    except ValueError as e:
        print(e)
        return best
    c.execute("INSERT INTO settings (key, value) VALUES ('last_alert', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
              [json.dumps({"ts": at.isoformat(sep=" "), "per_kg": best["per_kg"], "key": key})])
    return best


def check_source(c, src):
    """Przeszukuje listę produktów sklepu i zapisuje ceny wszystkich pasujących ofert (każdy rozmiar paczki)."""
    stamp = now().isoformat(sep=" ")
    try:
        cards = prices.parse_listing(prices.fetch(src["url"]), src["match"])
        if not cards:
            raise ValueError("Na liście nie znalazłem żadnych pasujących ofert.")
    except (ValueError, re.error) as e:
        c.execute("UPDATE sources SET checked=?, error=? WHERE id=?", [stamp, str(e), src["id"]])
        return
    seen = set()
    for card in cards:
        row = c.execute("SELECT id FROM variants WHERE source_id=? AND name=?", [src["id"], card["name"]]).fetchone()
        if row:
            vid = row["id"]
            c.execute("UPDATE variants SET count=?, can_g=?, checked=?, error=NULL WHERE id=?",
                      [card["count"], card["can_g"], stamp, vid])
        else:
            vid = c.execute("INSERT INTO variants (name, url, source, count, can_g, source_id, checked) VALUES (?,?,?,?,?,?,?)",
                            [card["name"], src["url"], "auto", card["count"], card["can_g"], src["id"], stamp]).lastrowid
        c.execute("INSERT INTO prices (variant_id, ts, price, abo) VALUES (?,?,?,?)", [vid, stamp, card["price"], card["abo"]])
        seen.add(vid)
    for r in c.execute("SELECT id FROM variants WHERE source_id=?", [src["id"]]).fetchall():
        if r["id"] not in seen:
            c.execute("UPDATE variants SET checked=?, error=? WHERE id=?",
                      [stamp, "Nie widać tej oferty na liście sklepu.", r["id"]])
    c.execute("UPDATE sources SET checked=?, error=NULL WHERE id=?", [stamp, src["id"]])


def check_all(force=False):
    """Sprawdza warianty, których czas minął, potem liczy koszyk i alert."""
    with LOCK, conn() as c:
        settings = load_settings(c)
        limit = now() - timedelta(hours=max(1, settings["interval_h"]))
        first = True
        for src in [dict(r) for r in c.execute("SELECT * FROM sources")]:
            if not force and src["checked"] and datetime.fromisoformat(src["checked"]) > limit:
                continue
            if not first:
                time.sleep(3)
            first = False
            check_source(c, src)
            c.commit()
        for v in [dict(r) for r in c.execute("SELECT * FROM variants WHERE active=1 AND source='zooplus' AND url IS NOT NULL")]:
            if not force and v["checked"] and datetime.fromisoformat(v["checked"]) > limit:
                continue
            if not first:
                time.sleep(3)                              # spokojnie, jeden wariant co kilka sekund
            first = False
            check_variant(c, v)
            c.commit()
        c.execute("DELETE FROM prices WHERE ts < ?", [(now() - timedelta(days=KEEP_DAYS)).isoformat(sep=" ")])
        snapshot_and_alert(c, settings)


def data():
    with conn() as c:
        settings = load_settings(c)
        variants = []
        for v in c.execute("SELECT * FROM variants ORDER BY id"):
            p = latest(c, v["id"])
            grams = v["count"] * v["can_g"]
            price = (p["abo"] if settings["use_abo"] and p and p["abo"] else p["price"]) if p else None
            variants.append({**dict(v), "grams": grams, "price": p["price"] if p else None, "abo": p["abo"] if p else None,
                             "price_ts": p["ts"] if p else None,
                             "per_kg": round(optimizer.per_kg(price, grams), 2) if price else None})
        usual, how = typical(c, settings)
        sources = [dict(r) for r in c.execute("SELECT * FROM sources ORDER BY id")]
        history = [dict(r) for r in c.execute("SELECT ts, per_kg, total FROM snapshots ORDER BY ts DESC LIMIT 120")][::-1]
        return {"settings": settings, "sources": sources, "variants": variants, "basket": basket(c, settings), "typical": usual,
                "typical_how": how, "history": history}


def add_variant(body):
    name = str(body.get("name") or "").strip()
    url = str(body.get("url") or "").strip() or None
    source = "zooplus" if url else "manual"
    if url and not url.startswith("https://"):
        raise ValueError("Adres musi zaczynać się od https://")
    pack = prices.parse_pack(name)
    count = int(body.get("count") or (pack[0] if pack else 0))
    can_g = int(body.get("can_g") or (pack[1] if pack else 0))
    if not name or count < 1 or can_g < 1:
        raise ValueError("Podaj nazwę oraz liczbę puszek w paczce i wagę puszki w gramach.")
    with conn() as c:
        c.execute("INSERT INTO variants (name, url, source, count, can_g) VALUES (?,?,?,?,?)",
                  [name, url, source, count, can_g])


def add_source(body):
    name = str(body.get("name") or "").strip()
    url = str(body.get("url") or "").strip()
    match = str(body.get("match") or name).strip()
    if not name or not url.startswith("https://") or not match:
        raise ValueError("Podaj nazwę, adres listy produktów (https://) i fragment nazwy produktu.")
    try:
        re.compile(match)
    except re.error:
        raise ValueError("Niepoprawny fragment nazwy.")
    with conn() as c:
        c.execute("INSERT INTO sources (name, url, match) VALUES (?,?,?)", [name, url, match])
    threading.Thread(target=check_all, kwargs={"force": True}, daemon=True).start()


def delete_source(body):
    with conn() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM variants WHERE source_id=?", [int(body["id"])])]
        for vid in ids:
            c.execute("DELETE FROM prices WHERE variant_id=?", [vid])
        c.execute("DELETE FROM variants WHERE source_id=?", [int(body["id"])])
        c.execute("DELETE FROM sources WHERE id=?", [int(body["id"])])


def delete_variant(body):
    with conn() as c:
        c.execute("DELETE FROM prices WHERE variant_id=?", [int(body["id"])])
        c.execute("DELETE FROM variants WHERE id=?", [int(body["id"])])


def toggle_variant(body):
    with conn() as c:
        c.execute("UPDATE variants SET active=? WHERE id=?", [1 if body.get("active") else 0, int(body["id"])])


def manual_price(body):
    """Ręcznie wpisana cena (np. z Allegro) - tylko jako porównanie, nie jest sprawdzana automatycznie."""
    price = float(str(body["price"]).replace(",", "."))
    if price <= 0:
        raise ValueError("Cena musi być dodatnia.")
    with conn() as c:
        c.execute("INSERT INTO prices (variant_id, ts, price, abo) VALUES (?,?,?,NULL)",
                  [int(body["id"]), now().isoformat(sep=" "), round(price, 2)])
        c.execute("UPDATE variants SET checked=?, error=NULL WHERE id=?", [now().isoformat(sep=" "), int(body["id"])])
    threading.Thread(target=check_all, daemon=True).start()


def settings_action(body):
    save_settings(body)


def check_now(body):
    threading.Thread(target=check_all, kwargs={"force": True}, daemon=True).start()


def test_notify(body):
    notify.send(str(body.get("notify") or ""), "Powiadomienia z aplikacji Ceny karmy działają.")


def diag(query):
    """Diagnostyka odczytu: co aplikacja widzi na stronie (do poprawiania parsera). id wariantu albo adres
    strony zooplus; grep to wyrażenie regularne, którego fragmenty tekstu zwracamy."""
    from urllib.parse import unquote, urlparse
    url = unquote(query.get("url", ""))
    if url:
        host = urlparse(url).hostname or ""
        if not (host == "zooplus.pl" or host.endswith(".zooplus.pl")):
            raise ValueError("Diagnostyka czyta tylko strony zooplus.pl.")
    else:
        with conn() as c:
            v = c.execute("SELECT * FROM variants WHERE id=?", [int(query.get("id", 0))]).fetchone()
        if not v or not v["url"]:
            raise ValueError("Wariant bez adresu.")
        url = v["url"]
    page = prices.fetch(url)
    text = prices.text_of(page)
    out = {"url": url, "bytes": len(page), "parsed": prices.parse(page), "text_start": text[:600],
           "around_zl": [text[max(0, m.start() - 80):m.end() + 40] for m in prices.PRICE.finditer(text)][:6]}
    if query.get("grep"):
        import re
        out["grep"] = [text[max(0, m.start() - 150):m.end() + 250] for m in re.finditer(unquote(query["grep"]), text)][:12]
    return out


ACTIONS = {"/api/source": add_source, "/api/source-delete": delete_source, "/api/variant": add_variant, "/api/variant-delete": delete_variant, "/api/variant-toggle": toggle_variant,
           "/api/price": manual_price, "/api/settings": settings_action, "/api/check": check_now,
           "/api/test-notify": test_notify}


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, mime="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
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
        path, _, query = self.path.partition("?")
        if path.endswith("/api/data"):
            self.send(200, data())
        elif path.endswith("/api/phones"):
            self.send(200, notify.services())
        elif path.endswith("/api/diag"):
            args = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
            try:
                self.send(200, diag(args))
            except ValueError as e:
                self.send(400, {"error": str(e)})
        elif path.endswith("/"):
            self.send(200, WEB.read_bytes(), "text/html")
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        path = self.path.replace("//", "/").split("?")[0]
        action = next((fn for key, fn in ACTIONS.items() if path.endswith(key)), None)
        size = int(self.headers.get("Content-Length") or 0)
        # tylko JSON: zwykły formularz z obcej strony nie przejdzie
        if not action or size > 100_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        try:
            action(json.loads(self.rfile.read(size)))
        except (ValueError, KeyError, TypeError) as e:
            return self.send(400, {"error": str(e)})
        self.send(200, data())

    def log_message(self, *args):
        pass


def watch():
    time.sleep(20)                                           # po starcie dajemy HA chwilę
    while True:
        try:
            check_all()
        except Exception as e:                               # pętla ma przetrwać chwilowy błąd
            print(f"Sprawdzanie cen: {e}")
        time.sleep(1800)


if __name__ == "__main__":
    with conn():
        pass
    threading.Thread(target=watch, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
