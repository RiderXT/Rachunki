"""Serwer aplikacji Tankowania (tylko biblioteka standardowa). Dane: SQLite w /data, kopia dla innych
aplikacji w /share/tankowania/tankowania.json."""
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import calc
import car
import drivvo
import reminders

DB = os.environ.get("DB_PATH", "/data/tankowania.sqlite")
EXPORT = Path(os.environ.get("EXPORT_PATH", "/share/tankowania/tankowania.json"))
ALLOW = os.environ.get("ALLOW_IP", "172.30.32.2")      # bramka ingress Home Assistant
WEB = Path(__file__).parent / "web" / "index.html"
SETTINGS = {"vehicle": "Moje auto", "tank": 50.0, "fuel": "LPG", "station": "Orlen",
            "notify": "", "car_entity": "", "avatar": "", "services": [], "km_before": 500, "days_before": 14}
ACTIVITIES = ["Wymiana oleju", "Filtr oleju", "Filtr powietrza", "Filtr kabinowy", "Filtry LPG", "Przegląd LPG",
              "Przegląd okresowy", "Badanie techniczne", "Klocki hamulcowe", "Tarcze hamulcowe", "Płyn hamulcowy",
              "Płyn chłodniczy", "Świece zapłonowe", "Wymiana opon", "Wyważanie kół", "Akumulator", "Wycieraczki",
              "Serwis klimatyzacji"]
LOCK = threading.Lock()                                  # powiadomienie nie może wyjść dwa razy


@contextmanager
def conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL,
        date TEXT NOT NULL, odometer INTEGER, liters REAL, total REAL NOT NULL, fuel TEXT, full INTEGER, note TEXT)""")
    if "missed" not in [r[1] for r in c.execute("PRAGMA table_info(entries)")]:
        c.execute("ALTER TABLE entries ADD COLUMN missed INTEGER DEFAULT 0")
    c.execute("""CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        due_odo INTEGER, due_date TEXT, every_km INTEGER, every_months INTEGER, notified TEXT)""")
    c.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
    if c.execute("PRAGMA user_version").fetchone()[0] < 1:
        # serwisy zaimportowane wcześniej jako wydatki dostają własny rodzaj
        for name in ACTIVITIES:
            c.execute("UPDATE entries SET kind='service' WHERE kind='expense' AND (note=? OR note LIKE ?)",
                      [name, name + " · %"])
        c.execute("PRAGMA user_version = 1")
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
    result = {"settings": settings, **calc.report(entries, float(settings["tank"]), settings["fuel"])}
    with conn() as c:
        items = [dict(r) for r in c.execute("SELECT * FROM reminders")]
    result["car_odometer"] = car.odometer(settings["car_entity"])
    current = max(result["odometer"], result["car_odometer"] or 0)
    result["current_odometer"] = current
    for r in items:
        r["state"], r["km_left"], r["days_left"] = reminders.status(
            r, current, date.today(), settings["km_before"], settings["days_before"])
    result["activities"] = ACTIVITIES + settings["services"]
    order = {"due": 0, "soon": 1, "ok": 2}
    result["reminders"] = sorted(items, key=lambda r: (order[r["state"]], r["name"]))
    return result


def current_odometer(entries, values):
    """Najwyższy znany przebieg: z wpisów albo z auta."""
    return max([e["odometer"] or 0 for e in entries] + [car.odometer(values["car_entity"]) or 0])


def notify_due():
    with LOCK:
        entries, values = load()
        odometer = current_odometer(entries, values)
        with conn() as c:
            reminders.check(c, odometer, values)


def watch():
    while True:
        try:
            notify_due()
        except Exception as e:                           # pętla ma przetrwać chwilowy błąd
            print(f"Przypomnienia: {e}")
        time.sleep(3600)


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
    if kind not in ("fuel", "expense", "service"):
        raise ValueError("Nieznany rodzaj wpisu.")
    when = datetime.fromisoformat(str(body.get("date"))).strftime("%Y-%m-%dT%H:%M")
    cost = str(body.get("total") or "").strip()
    free = kind == "service" and cost in ("", "0", "0.0", "0,00", "0.00")     # np. serwis w cenie
    total = 0.0 if free else round(number(cost, "koszt"), 2)
    eid = body.get("id")
    odometer = body.get("odometer")
    odometer = int(number(odometer, "licznik")) if kind == "fuel" or odometer else None
    liters = round(number(body.get("liters"), "litry"), 3) if kind == "fuel" else None
    note = str(body.get("note") or "")[:100]
    activities = []
    if kind == "service":
        chosen = body.get("activities")
        for name in chosen if isinstance(chosen, list) else []:
            # przecinek i " · " rozdzielają czynności i miejsce w opisie wpisu
            name = " ".join(str(name).replace(" · ", " ").replace(",", " ").split())[:60]
            if name and name not in activities:
                activities.append(name)
        if not activities:
            raise ValueError("Zaznacz albo dodaj czynność serwisową.")
        place = str(body.get("place") or "").strip()[:60]
        note = ", ".join(activities) + (f" · {place}" if place else "")
        if len(note) > 500:
            raise ValueError("Za dużo czynności w jednym wpisie.")
    missed = int(bool(body.get("missed"))) if kind == "fuel" else 0
    row = [kind, when, odometer, liters, total, str(body.get("fuel") or "")[:20] if kind == "fuel" else None,
           int(bool(body.get("full"))) if kind == "fuel" else None, note, missed]
    if activities:
        custom = load()[1]["services"]
        new = [a for a in activities if a not in ACTIVITIES + custom]
        if new:
            store({"services": custom + new})
    with conn() as c:
        if kind == "fuel":
            # Między różnymi paliwami licznik może stać w miejscu (benzyna dolana bez jazdy);
            # dla paliwa do statystyk musi rosnąć.
            main = c.execute("SELECT value FROM settings WHERE key='fuel'").fetchone()
            main = json.loads(main[0]) if main else SETTINGS["fuel"]
            others = "SELECT odometer, fuel FROM entries WHERE kind='fuel' AND id IS NOT ? AND date"
            for p in c.execute(others + " < ?", [eid, when]):
                if odometer < p[0] or (odometer == p[0] and row[5] == p[1] == main):
                    raise ValueError(f"Licznik musi być większy niż {p[0]} km.")
            for n in c.execute(others + " > ?", [eid, when]):
                if odometer > n[0] or (odometer == n[0] and row[5] == n[1] == main):
                    raise ValueError(f"Licznik musi być mniejszy niż {n[0]} km (późniejsze tankowanie).")
        if eid:
            c.execute("UPDATE entries SET kind=?, date=?, odometer=?, liters=?, total=?, fuel=?, full=?, note=?, "
                      "missed=? WHERE id=?", [*row, int(eid)])
        else:
            c.execute("INSERT INTO entries (kind, date, odometer, liters, total, fuel, full, note, missed) "
                      "VALUES (?,?,?,?,?,?,?,?,?)", row)


def delete(body):
    with conn() as c:
        c.execute("DELETE FROM entries WHERE id=?", [int(body["id"])])


def settings(body):
    values = {k: str(body.get(k) or SETTINGS[k])[:40] for k in ("vehicle", "fuel", "station")}
    values["tank"] = number(body.get("tank"), "pojemność baku")
    values["car_entity"] = str(body.get("car_entity") or "")[:120]
    values["notify"] = str(body.get("notify") or "")[:80]
    values["km_before"] = int(number(body.get("km_before"), "wyprzedzenie w km"))
    values["days_before"] = int(number(body.get("days_before"), "wyprzedzenie w dniach"))
    store(values)


def store(values):
    with conn() as c:
        c.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", [(k, json.dumps(v)) for k, v in values.items()])


def reminder_save(body):
    name = str(body.get("name") or "").strip()[:60]
    if not name:
        raise ValueError("Podaj nazwę.")
    whole = lambda key, label: int(number(body[key], label)) if body.get(key) else None
    due_date = date.fromisoformat(body["due_date"]).isoformat() if body.get("due_date") else None
    row = [name, whole("due_odo", "przebieg"), due_date, whole("every_km", "co ile km"),
           whole("every_months", "co ile miesięcy")]
    if not row[1] and not row[2]:
        raise ValueError("Podaj przebieg albo datę.")
    with conn() as c:
        if body.get("id"):
            c.execute("UPDATE reminders SET name=?, due_odo=?, due_date=?, every_km=?, every_months=?, notified=NULL "
                      "WHERE id=?", [*row, int(body["id"])])
        else:
            c.execute("INSERT INTO reminders (name, due_odo, due_date, every_km, every_months) VALUES (?,?,?,?,?)", row)


def reminder_done(body):
    """Wykonane: przesuwa termin o ustawiony odstęp, a bez odstępu usuwa przypomnienie."""
    odometer = current_odometer(*load())
    with conn() as c:
        r = c.execute("SELECT * FROM reminders WHERE id=?", [int(body["id"])]).fetchone()
        if not r:
            return
        due_odo = odometer + r["every_km"] if r["every_km"] else None
        due_date = None
        if r["every_months"]:
            due_date = reminders.add_months(date.today(), r["every_months"]).isoformat()
        if due_odo or due_date:
            c.execute("UPDATE reminders SET due_odo=?, due_date=?, notified=NULL WHERE id=?",
                      [due_odo, due_date, r["id"]])
        else:
            c.execute("DELETE FROM reminders WHERE id=?", [r["id"]])


def reminder_delete(body):
    with conn() as c:
        c.execute("DELETE FROM reminders WHERE id=?", [int(body["id"])])


def import_csv(body):
    vehicle, rows = drivvo.parse(str(body.get("csv") or ""))
    keys = ("kind", "date", "odometer", "liters", "total", "fuel", "full", "note", "missed")
    with conn() as c:
        for e in rows:                                   # ponowny import nie dubluje wpisów
            same = c.execute("SELECT 1 FROM entries WHERE (kind='fuel')=(?='fuel') AND date=? AND total=? AND IFNULL(fuel,'')=? "
                             "AND (kind='fuel' OR note=?)",
                             [e["kind"], e["date"], e["total"], e["fuel"] or "", e["note"]]).fetchone()
            if not same:
                c.execute(f"INSERT INTO entries ({','.join(keys)}) VALUES (?,?,?,?,?,?,?,?,?)", [e[k] for k in keys])
    store(vehicle)


def avatar(body):
    """Własny obrazek auta (pomniejszony w przeglądarce); pusty przywraca ikonę."""
    image = str(body.get("image") or "")
    if image and not re.fullmatch(r"data:image/(png|jpeg);base64,[A-Za-z0-9+/=]{1,200000}", image):
        raise ValueError("Nie udało się odczytać obrazka.")
    store({"avatar": image})


def service_remove(body):
    """Usuwa własną czynność z listy; zapisane wpisy zostają."""
    store({"services": [a for a in load()[1]["services"] if a != body.get("activity")]})


def test_notify(body):
    reminders.send(str(body.get("notify") or ""), "Powiadomienia z aplikacji Tankowania działają.")


ACTIONS = {"/api/save": save, "/api/delete": delete, "/api/settings": settings, "/api/reminder": reminder_save,
           "/api/reminder-done": reminder_done, "/api/reminder-delete": reminder_delete,
           "/api/import": import_csv, "/api/test-notify": test_notify, "/api/avatar": avatar,
           "/api/service-remove": service_remove}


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
        elif path.endswith("/api/phones"):
            self.send(200, reminders.services())
        elif path.endswith("/api/sensors"):
            self.send(200, car.sensors())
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
        if not action or size > 500_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        try:
            action(json.loads(self.rfile.read(size)))
        except (ValueError, KeyError, TypeError) as e:
            return self.send(400, {"error": str(e)})
        export()
        threading.Thread(target=notify_due, daemon=True).start()
        self.send(200, data())

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    export()
    threading.Thread(target=watch, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8099"))), Handler).serve_forever()
