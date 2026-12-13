"""Panel Clash of Clans (ingress) + kolektor w tle. Dane: SQLite w /data."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import stats
from collector import Collector

DB = os.environ.get("DB_PATH", "/data/coc.sqlite")
OPTIONS = os.environ.get("OPTIONS_PATH", "/data/options.json")
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")      # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"

collector = Collector(json.loads(Path(OPTIONS).read_text()), DB)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.client_address[0] != ALLOW:
            return self.send_error(403)
        if self.path.split("?")[0].endswith("/api/data"):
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

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    threading.Thread(target=collector.loop, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
