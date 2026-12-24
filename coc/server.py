"""Panel Clash of Clans (ingress) + kolektor w tle. Dane: SQLite w /data."""
import json
import os
import re
import threading
import time
import urllib.parse
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import armies
import icons
import stats
import village
from collector import Collector

DB = os.environ.get("DB_PATH", "/data/coc.sqlite")
OPTIONS = os.environ.get("OPTIONS_PATH", "/data/options.json")
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")      # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"
ICONS = Path(os.environ.get("ICONS_PATH", "/share/coc-icons"))  # własne ikony użytkownika (mają pierwszeństwo)
CACHE = Path(os.environ.get("ICON_CACHE", "/data/icons"))       # pobrane z Fan Kit
TYPES = {".png": "image/png", ".webp": "image/webp"}


def icon(name):
    """Plik ikony po nazwie jednostki: 'P.E.K.K.A' -> pekka.png / pekka.webp."""
    if re.fullmatch(r"[a-z0-9]+", name):
        for folder in (ICONS, CACHE):
            for ext, kind in TYPES.items():
                f = folder / (name + ext)
                if f.is_file():
                    return f.read_bytes(), kind
    return None

collector = Collector(json.loads(Path(OPTIONS).read_text()), DB)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.client_address[0] != ALLOW:
            return self.send_error(403)
        path = self.path.split("?")[0]
        if "/api/icon/" in path:
            found = icon(path.rsplit("/", 1)[1])
            if not found:
                return self.send_error(404)
            body, kind = found
        elif path.endswith("/api/armies"):
            qs = urllib.parse.parse_qs(self.path.partition("?")[2])
            one = lambda k, d: (qs.get(k) or [d])[0]
            try:
                days = max(0, min(int(one("d", "30")), 3650))
                data = armies.build(DB, collector.player, one("s", "atk_me"), days, one("t", "all"))
            except Exception as e:
                data = {"error": repr(e)}
            body = json.dumps(data).encode()
            kind = "application/json"
        elif path.endswith("/api/ui"):
            with closing(stats.db(DB)) as c:
                row = c.execute("SELECT body FROM docs WHERE key='ui'").fetchone()
            body = (row[0] if row else "{}").encode()
            kind = "application/json"
        elif path.endswith("/api/notifyservices"):
            body = json.dumps(collector.notify_services()).encode()
            kind = "application/json"
        elif path.endswith("/api/data"):
            body = json.dumps(stats.build(DB, collector.clan, collector.player, collector.error,
                                              dict(lastRun=collector.last_run, every=300, busy=collector.pending, now=int(time.time())))).encode()
            kind = "application/json"
        else:
            body, kind = WEB.read_bytes(), "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        """Wgranie eksportu wioski z gry: POST /api/village z plikiem JSON (limit 3 MB)."""
        if self.client_address[0] != ALLOW:
            return self.send_error(403)
        route = self.path.split("?")[0]
        if route.endswith("/api/refresh"):
            if time.time() - collector.last_force < 60:
                return self.reply(429, {"ok": False, "error": "Odświeżenie było przed chwilą, spróbuj za minutę."})
            collector.last_force = time.time()
            collector.pending = True
            collector.wake.set()
            return self.reply(200, {"ok": True})
        if route.endswith("/api/wikirefresh"):
            collector.wiki_force = True
            collector.wake.set()
            return self.reply(200, {"ok": True})
        if route.endswith("/api/ui"):
            return self.ui_state()
        if route.endswith("/api/settings") or route.endswith("/api/notifytest"):
            return self.settings(route)
        if not route.endswith("/api/village"):
            return self.send_error(403)
        try:
            raw = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 3_000_000)))
            tag = str(raw["tag"]).lstrip("#").upper()
            assert isinstance(raw["buildings"], list)
            village.analyze(raw)                      # sprawdzenie, że plik da się przeliczyć
            with closing(stats.db(DB)) as c:
                c.execute("REPLACE INTO docs VALUES (?,?,?)", ("village:" + tag, int(time.time()), json.dumps(raw)))
                c.commit()
            body, code = b'{"ok":true}', 200
        except Exception:
            body, code = json.dumps({"ok": False, "error": "To nie wygląda na eksport wioski z gry."}).encode(), 400
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    UI_KEYS = ("eqp", "eqlv", "eqnext", "plnext", "plan", "plpx", "pb", "hx", "vhid", "hd")

    def ui_state(self):
        """Stan widoku (kolejka ekwipunku, posiadana ruda, plan budowniczych, ukryte zakładki), wspólny dla wszystkich urządzeń."""
        try:
            data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 400_000)))
            with closing(stats.db(DB)) as c:
                row = c.execute("SELECT body FROM docs WHERE key='ui'").fetchone()
                cur = json.loads(row[0]) if row else {}
                for k, v in data.items():
                    if k in self.UI_KEYS and isinstance(v, str) and len(v) <= 100_000:
                        cur[k] = v
                c.execute("REPLACE INTO docs VALUES (?,?,?)", ("ui", int(time.time()), json.dumps(cur)))
                c.commit()
            self.reply(200, {"ok": True})
        except Exception as e:
            self.reply(400, {"ok": False, "error": str(e)})

    def settings(self, route):
        """Ustawienia ze strony: tagi klanu i gracza, bonus Gold Pass, powiadomienia."""
        try:
            data = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 20_000)))
            with closing(stats.db(DB)) as c:
                if route.endswith("/api/notifytest"):
                    collector.send(data["service"], "Clash of Clans", "Test powiadomienia z dodatku Clash of Clans.")
                    return self.reply(200, {"ok": True})
                cur = collector.get_settings(c)
                for k in ("clan_tag", "player_tag"):
                    if k in data:
                        t = "#" + str(data[k]).strip().lstrip("#").upper().replace("O", "0")
                        if not re.fullmatch(r"#[0289PYLQGRJCUV]{3,12}", t):
                            return self.reply(400, {"ok": False, "error": "Nieprawidłowy tag: " + str(data[k])})
                        cur[k] = t
                for k in ("builder_boost", "research_boost"):
                    if k in data:
                        cur[k] = int(data[k]) if int(data[k]) in (0, 10, 15, 20) else 0
                        cur["boost_month"] = time.strftime("%Y-%m")
                if "notify" in data:
                    n = data["notify"]
                    cur["notify"] = dict(on=bool(n.get("on")), helpers=bool(n.get("helpers")), service=str(n.get("service", ""))[:80],
                                         hours=min(max(float(n.get("hours", 2)), 0.5), 23),
                                         prospector=bool(n.get("prospector")), prospector_reset=int(n.get("prospector_reset", 21600)) % 86400)
                c.execute("REPLACE INTO docs VALUES (?,?,?)", ("settings", int(time.time()), json.dumps(cur)))
                c.commit()
            collector.wake.set()
            self.reply(200, {"ok": True})
        except Exception as e:
            self.reply(400, {"ok": False, "error": "Nie udało się zapisać: " + str(e)})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=collector.loop, daemon=True).start()
    threading.Thread(target=lambda: (icons.fetch(CACHE), icons.fetch_buildings(CACHE), icons.fetch_extra(CACHE)), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
