"""Aplikacja Nadzór: silnik reguł + panel konfiguracji (ingress). Zapisuje tylko własną konfigurację i stan w /data."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import defaults
import engine
import ha

ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")        # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"
E = engine.Engine()


def overview():
    with E.lock:
        alerts = sorted(E.st["alerts"].values(), key=lambda a: (engine.SEV_ORDER.get(a["sev"], 9), a["first"]))
        rules = [{"id": r["id"], "name": r["name"], "type": r["type"], "enabled": r["enabled"], "severity": r["severity"],
                  "n": E.status.get(r["id"], {}).get("n", 0), "error": E.status.get(r["id"], {}).get("error", "")} for r in E.cfg["rules"]]
        learned = {k.split(":", 1)[1].rsplit(":", 1)[0]: v for k, v in E.st["baseline"].items() if v.get("p95") or v.get("median") is not None}
        alerts = [dict(a) for a in alerts]
    for a in alerts:
        a["links"] = E.links(a.get("entities", [])[:8])
    with E.lock:
        return {"alerts": alerts, "log": E.st["log"][:60], "rules": rules, "last_run": E.st.get("last_run"), "ha_ok": E.st.get("ha_ok", False),
                "targets": E.cfg["settings"]["targets"], "learned": learned, "tz": str(E.tz)}


def config():
    with E.lock:
        return {"config": E.cfg, "types": defaults.TYPES, "severities": defaults.SEVERITIES, "defaults": defaults.default()["rules"]}


def entities():
    st = ha.states() or {}
    return sorted(st)


def post(path, body):
    if path == "config":
        E.set_config(body)
        return {"ok": True}
    if path == "run":
        E.cycle()                                      # od razu, żeby odpowiedź zawierała świeży wynik
        return {"ok": True}
    if path == "test":
        ok = E.send("Nadzór: test powiadomienia", "Jeśli to widzisz, powiadomienia działają.", "warn", "nadzor_test")
        return {"ok": ok}
    key = str(body.get("key", ""))
    with E.lock:
        a = E.st["alerts"].get(key)
        if a is None:
            return {"ok": False}
        if path == "ack":
            hours = max(1, min(int(body.get("hours", 24)), 24 * 30))
            a["ack_until"] = (engine.now_utc() + engine.timedelta(hours=hours)).isoformat()
            E.log("info", f"Wyciszono na {hours} h: {a['title']}", "", a["rule"])
        elif path == "unack":
            a["ack_until"] = None
        elif path == "ignore":
            for r in E.cfg["rules"]:
                if r["id"] == a["rule"]:
                    r["params"]["ignore"] = sorted(set(r["params"].get("ignore", [])) | set(a["entities"]))
            E._save("config.json", E.cfg)
            E.st["alerts"].pop(key, None)
            E.log("info", f"Ignorowane: {a['title']}", "Dodano do listy ignorowanych w regule.", a["rule"])
        else:
            return {"ok": False}
        E.save_state()
    return {"ok": True}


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
        p = urlparse(self.path).path
        if p.endswith("/api/overview"):
            self.send(200, overview())
        elif p.endswith("/api/config"):
            self.send(200, config())
        elif p.endswith("/api/entities"):
            self.send(200, {"entities": entities(), "notify": E.notify_services()})
        elif p.endswith("/"):
            self.send(200, WEB.read_bytes(), "text/html")
        else:
            self.send(404, {"error": "not found"})

    def do_POST(self):
        if not self.allowed():
            return
        size = int(self.headers.get("Content-Length") or 0)
        if size > 300_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        try:
            body = json.loads(self.rfile.read(size) or b"{}")
            name = urlparse(self.path).path.rstrip("/").rsplit("/api/", 1)[-1]
            if not isinstance(body, dict) or name not in ("config", "run", "test", "ack", "unack", "ignore"):
                return self.send(400, {"error": "niedozwolona akcja"})
            self.send(200, post(name, body))
        except (ValueError, TypeError):
            self.send(400, {"error": "złe żądanie"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    E.start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
