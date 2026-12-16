"""Panel Clash of Clans (ingress) + kolektor w tle. Dane: SQLite w /data."""
import json
import os
import re
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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
        elif path.endswith("/api/data"):
            body = json.dumps(stats.build(DB, collector.clan, collector.player, collector.error)).encode()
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
        if self.client_address[0] != ALLOW or not self.path.split("?")[0].endswith("/api/village"):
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

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=collector.loop, daemon=True).start()
    threading.Thread(target=icons.fetch, args=(CACHE,), daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
