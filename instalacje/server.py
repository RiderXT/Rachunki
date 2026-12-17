"""Serwer aplikacji Instalacje (tylko biblioteka standardowa): odczyt stanu instalacji domu z Home Assistanta
i kilka wąskich akcji (przełączniki trybów nawadniania). Nic nie jest zapisywane na dysku."""
import json
import os
import threading
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import layout

API = os.environ.get("HA_API_URL", "http://supervisor/core/api/")
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")        # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"
READ = set(layout.entities())
PRESS = {b["entity"] for d in layout.DEVICES for b in d["buttons"]}
TOGGLE = {b["entity"] for d in layout.DEVICES for b in d.get("toggles", [])}
CACHE = {}
LOCK = threading.Lock()


def ha(path, body=None):
    """Zapytanie do API Home Assistanta; None zamiast wyjątku, gdy coś jest niedostępne."""
    req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                                                      "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except (OSError, ValueError):
        return None


def cached(key, ttl, load):
    with LOCK:
        hit = CACHE.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
    value = load()
    if value is not None:
        with LOCK:
            CACHE[key] = (time.time(), value)
    return value


def states():
    rows = cached("states", 4, lambda: ha("states")) or []
    return {r["entity_id"]: {"state": r["state"], "unit": r["attributes"].get("unit_of_measurement", ""),
                             "name": r["attributes"].get("friendly_name", ""),
                             "errors": [str(x) for x in r["attributes"]["errors"]] if isinstance(r["attributes"].get("errors"), list) else []}
            for r in rows if r["entity_id"] in READ}


def data():
    return {"devices": layout.public(), "states": states(), "now": datetime.now(timezone.utc).isoformat()}


def history(entities, hours, daily=False, points=60):
    """Średnie z odcinków czasu (wykres liniowy) albo maksimum z każdej doby (daily - dla liczników dziennych)."""
    entities = [e for e in entities if e in READ]
    hours = max(1, min(hours, 336 if daily else 168))

    def fetch(names, start):
        # bez end_time Home Assistant zwraca tylko dobę od początku okna - dłuższe wykresy urywały się w połowie
        end = datetime.now(timezone.utc)
        return ha(f"history/period/{start.strftime('%Y-%m-%dT%H:%M:%S')}+00:00?filter_entity_id={','.join(names)}"
                  f"&end_time={end.strftime('%Y-%m-%dT%H:%M:%S')}%2B00:00&minimal_response&no_attributes")

    def load():
        now = datetime.now(timezone.utc)
        if daily:
            # osobne zapytanie na każdą dobę: długie okno Home Assistant potrafi zwrócić pustą odpowiedź
            days = max(1, hours // 24)
            first = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
            out = {"_days": [(first + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]}
            for ent in entities:
                out[ent] = [None] * days
            for i in range(days):
                begin = first + timedelta(days=i)
                end = begin + timedelta(days=1)
                raw = ha(f"history/period/{begin.strftime('%Y-%m-%dT%H:%M:%S')}+00:00?filter_entity_id={','.join(entities)}"
                         f"&end_time={end.strftime('%Y-%m-%dT%H:%M:%S')}%2B00:00&minimal_response&no_attributes")
                if raw is None:
                    return None
                for rows in raw:
                    if not rows:
                        continue
                    name = rows[0].get("entity_id") or (entities[0] if len(entities) == 1 else None)
                    if name not in out:
                        continue
                    for r in rows:
                        try:
                            value = float(r["state"])
                            when = datetime.fromisoformat(r.get("last_changed") or r["last_updated"]).timestamp()
                        except (ValueError, KeyError, TypeError):
                            continue
                        if begin.timestamp() <= when < end.timestamp() and (out[name][i] is None or value > out[name][i]):
                            out[name][i] = round(value, 2)
            return out
        start = now - timedelta(hours=hours)
        raw = fetch(entities, start)
        if raw is None:
            return None
        out, span = {}, hours * 3600 / points
        for rows in raw:
            if not rows:
                continue
            # minimalna odpowiedź podaje entity_id tylko w pierwszym wierszu
            name = rows[0].get("entity_id") or (entities[0] if len(entities) == 1 else None)
            if name is None:
                continue
            buckets = [[] for _ in range(points)]
            for r in rows:
                try:
                    value = float(r["state"])
                    when = datetime.fromisoformat(r.get("last_changed") or r["last_updated"]).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                i = int((when - start.timestamp()) // span)
                buckets[min(max(i, 0), points - 1)].append(value)
            series, last = [], None
            for b in buckets:
                last = sum(b) / len(b) if b else last
                series.append(None if last is None else round(last, 2))
            out[name] = series
        return out
    return cached(("h", tuple(entities), hours, daily), 120, load) or {}


def service(domain, name, entity):
    return ha(f"services/{domain}/{name}", {"entity_id": entity}) is not None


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
        url = urlparse(self.path)
        if url.path.endswith("/api/data"):
            self.send(200, data())
        elif url.path.endswith("/api/history"):
            q = parse_qs(url.query)
            try:
                hours = int(q.get("h", ["24"])[0])
            except ValueError:
                hours = 24
            self.send(200, history(q.get("e", [""])[0].split(","), hours, q.get("d", ["0"])[0] == "1"))
        elif url.path.endswith("/"):
            self.send(200, WEB.read_bytes(), "text/html")
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        size = int(self.headers.get("Content-Length") or 0)
        # tylko JSON: zwykły formularz z obcej strony nie przejdzie
        if size > 10_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        try:
            entity = json.loads(self.rfile.read(size)).get("entity", "")
        except ValueError:
            return self.send(400, {"error": "złe żądanie"})
        path = self.path.rstrip("/")
        if path.endswith("/api/press") and entity in PRESS:
            ok = service("button", "press", entity)
        elif path.endswith("/api/toggle") and entity in TOGGLE:
            ok = service(entity.split(".")[0], "toggle", entity)
        else:
            return self.send(400, {"error": "niedozwolona akcja"})
        CACHE.pop("states", None)
        self.send(200 if ok else 502, {"ok": ok})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
