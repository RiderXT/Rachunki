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
from urllib.parse import parse_qs

import calc
import car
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
# ustawienia osobne dla każdego pojazdu (klucz w API -> kolumna); reszta jest wspólna
VEHICLE = {"vehicle": "name", "tank": "tank", "fuel": "fuel", "station": "station", "car_entity": "car_entity",
           "avatar": "avatar"}
FUELS = ("LPG", "Benzyna 95", "Benzyna 98", "Diesel")
CTX = threading.local()                                  # pojazd wybrany w bieżącym żądaniu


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
    c.execute("""CREATE TABLE IF NOT EXISTS vehicles (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
        tank REAL, fuel TEXT, station TEXT, car_entity TEXT, avatar TEXT)""")
    if c.execute("PRAGMA user_version").fetchone()[0] < 2:
        # dotychczasowe dane stają się pierwszym pojazdem
        old = {r["key"]: json.loads(r["value"]) for r in c.execute("SELECT * FROM settings")}
        c.execute(f"INSERT INTO vehicles (id, {','.join(VEHICLE.values())}) VALUES (1,?,?,?,?,?,?)",
                  [old.get(k, SETTINGS[k]) for k in VEHICLE])
        for table in ("entries", "reminders"):
            c.execute(f"ALTER TABLE {table} ADD COLUMN vehicle_id INTEGER NOT NULL DEFAULT 1")
        c.execute("PRAGMA user_version = 2")
    try:
        yield c
        c.commit()
    finally:
        c.close()


def vehicles():
    with conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM vehicles ORDER BY id")]


def current():
    """Wybrany pojazd; nieznany albo niepodany oznacza pierwszy."""
    found = vehicles()
    return next((v for v in found if v["id"] == getattr(CTX, "vehicle", None)), found[0])


def load():
    """Wpisy wybranego pojazdu i ustawienia (wspólne plus jego własne)."""
    v = current()
    with conn() as c:
        entries = [dict(r) for r in c.execute("SELECT * FROM entries WHERE vehicle_id=?", [v["id"]])]
        settings = {**SETTINGS, **{r["key"]: json.loads(r["value"]) for r in c.execute("SELECT * FROM settings")}}
    settings.update({key: v[column] for key, column in VEHICLE.items()})
    return entries, settings


def data():
    entries, settings = load()
    result = {"settings": settings, **calc.report(entries, float(settings["tank"]), settings["fuel"])}
    with conn() as c:
        items = [dict(r) for r in c.execute("SELECT * FROM reminders WHERE vehicle_id=?", [current()["id"]])]
    result["car_odometer"] = car.odometer(settings["car_entity"])
    odometer = max(result["odometer"], result["car_odometer"] or 0)
    result["current_odometer"] = odometer
    for r in items:
        r["state"], r["km_left"], r["days_left"] = reminders.status(
            r, odometer, date.today(), settings["km_before"], settings["days_before"])
    result["vehicle_id"] = current()["id"]
    result["vehicles"] = [{k: v[k] for k in ("id", "name", "avatar")} for v in vehicles()]
    result["activities"] = ACTIVITIES + settings["services"]
    order = {"due": 0, "soon": 1, "ok": 2}
    result["reminders"] = sorted(items, key=lambda r: (order[r["state"]], r["name"]))
    return result


def period_report(query):
    """Raport z wybranego okresu: ?from=RRRR-MM-DD&to=RRRR-MM-DD (oba opcjonalne)."""
    params = parse_qs(query)
    day = lambda key: date.fromisoformat(params[key][0]).isoformat() if key in params else None
    entries, settings = load()
    return calc.report(entries, float(settings["tank"]), settings["fuel"], day("from"), day("to"))


def current_odometer(entries, values):
    """Najwyższy znany przebieg: z wpisów albo z auta."""
    return max([e["odometer"] or 0 for e in entries] + [car.odometer(values["car_entity"]) or 0])


FUEL_KM = 50                                             # powiadom, gdy do przewidywanego tankowania zostało tyle km


def fuel_check(c, entries, values, odometer, v, many):
    """Jedno powiadomienie na każde tankowanie, gdy zbliża się przewidywane następne. Tylko w godzinach 8-21."""
    now = datetime.now()
    if not values.get("notify") or not 8 <= now.hour < 21 or not entries:
        return
    nxt = calc.report(entries, float(values["tank"]), values["fuel"])["next"]
    if not nxt:
        return
    left = nxt["odometer"] - odometer
    last = max(e["odometer"] or 0 for e in entries)
    key = f"fuel_notified_{v['id']}"
    row = c.execute("SELECT value FROM settings WHERE key=?", [key]).fetchone()
    if left > FUEL_KM or (row and json.loads(row["value"]) == last):
        return
    text = (f"{v['name']} · " if many else "") + (
        f"Czas zatankować? Przewidywane tankowanie za ok. {left} km (około {nxt['odometer']} km, {nxt['date']})."
        if left > 0 else f"Czas zatankować? Przewidywany przebieg do tankowania ({nxt['odometer']} km) już osiągnięty.")
    try:
        reminders.send(values["notify"], text)
    except ValueError as e:
        print(e)
        return
    c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", [key, json.dumps(last)])


def notify_due():
    with LOCK:
        found = vehicles()
        chosen = getattr(CTX, "vehicle", None)
        try:
            for v in found:
                CTX.vehicle = v["id"]
                entries, values = load()
                odometer = current_odometer(entries, values)
                with conn() as c:
                    reminders.check(c, odometer, values, vehicle=v["id"],
                                    prefix=f"{v['name']} · " if len(found) > 1 else "")
                    fuel_check(c, entries, values, odometer, v, len(found) > 1)
        finally:
            CTX.vehicle = chosen


def watch():
    while True:
        try:
            notify_due()
        except Exception as e:                           # pętla ma przetrwać chwilowy błąd
            print(f"Przypomnienia: {e}")
        time.sleep(3600)


def export():
    with conn() as c:
        entries = [dict(r) for r in c.execute("SELECT e.*, v.name AS vehicle FROM entries e "
                                              "JOIN vehicles v ON v.id = e.vehicle_id")]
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
    vehicle, main = current()["id"], current()["fuel"]
    with conn() as c:
        if kind == "fuel":
            # Między różnymi paliwami licznik może stać w miejscu (benzyna dolana bez jazdy);
            # dla paliwa do statystyk musi rosnąć.
            others = f"SELECT odometer, fuel FROM entries WHERE kind='fuel' AND vehicle_id={int(vehicle)} AND id IS NOT ? AND date"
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
            c.execute("INSERT INTO entries (kind, date, odometer, liters, total, fuel, full, note, missed, vehicle_id) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)", [*row, vehicle])
    if kind == "fuel" and not eid:
        car.refresh(current()["car_entity"])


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
    vehicle = current()["id"]
    with conn() as c:
        for key in [k for k in values if k in VEHICLE]:
            c.execute(f"UPDATE vehicles SET {VEHICLE[key]}=? WHERE id=?", [values[key], vehicle])
        values = {k: v for k, v in values.items() if k not in VEHICLE}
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
    vehicle = current()["id"]
    with conn() as c:
        if body.get("id"):
            c.execute("UPDATE reminders SET name=?, due_odo=?, due_date=?, every_km=?, every_months=?, notified=NULL "
                      "WHERE id=?", [*row, int(body["id"])])
        else:
            c.execute("INSERT INTO reminders (name, due_odo, due_date, every_km, every_months, vehicle_id) "
                      "VALUES (?,?,?,?,?,?)", [*row, vehicle])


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


def avatar(body):
    """Własny obrazek auta (pomniejszony w przeglądarce); pusty przywraca ikonę."""
    image = str(body.get("image") or "")
    if image and not re.fullmatch(r"data:image/(png|jpeg);base64,[A-Za-z0-9+/=]{1,200000}", image):
        raise ValueError("Nie udało się odczytać obrazka.")
    store({"avatar": image})


def vehicle_add(body):
    name = str(body.get("name") or "").strip()[:40]
    if not name:
        raise ValueError("Podaj nazwę pojazdu.")
    fuel = body.get("fuel") if body.get("fuel") in FUELS else FUELS[0]
    tank = number(body.get("tank"), "pojemność baku")
    with conn() as c:
        # przebieg z HA wyłączony: automat mógłby przypisać nowemu pojazdowi licznik innego auta
        CTX.vehicle = c.execute("INSERT INTO vehicles (name, tank, fuel, station, car_entity, avatar) "
                                "VALUES (?,?,?,?,'off','')", [name, tank, fuel, SETTINGS["station"]]).lastrowid


def vehicle_delete(body):
    """Usuwa pojazd razem z jego wpisami i przypomnieniami. Ostatniego usunąć nie można."""
    vid = int(body["id"])
    if len(vehicles()) < 2:
        raise ValueError("Nie można usunąć jedynego pojazdu.")
    with conn() as c:
        for table, column in (("entries", "vehicle_id"), ("reminders", "vehicle_id"), ("vehicles", "id")):
            c.execute(f"DELETE FROM {table} WHERE {column}=?", [vid])
    CTX.vehicle = None


def service_remove(body):
    """Usuwa własną czynność z listy; zapisane wpisy zostają."""
    store({"services": [a for a in load()[1]["services"] if a != body.get("activity")]})


def test_notify(body):
    reminders.send(str(body.get("notify") or ""), "Powiadomienia z aplikacji Tankowania działają.")


ACTIONS = {"/api/save": save, "/api/delete": delete, "/api/settings": settings, "/api/reminder": reminder_save,
           "/api/reminder-done": reminder_done, "/api/reminder-delete": reminder_delete,
           "/api/test-notify": test_notify, "/api/avatar": avatar,
           "/api/service-remove": service_remove,
           "/api/vehicle-add": vehicle_add, "/api/vehicle-delete": vehicle_delete}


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

    def select_vehicle(self):
        value = self.headers.get("X-Vehicle", "")
        CTX.vehicle = int(value) if value.isdigit() else None

    def do_GET(self):
        if not self.allowed():
            return
        self.select_vehicle()
        path = self.path.split("?")[0]
        if path.endswith("/api/data"):
            self.send(200, data())
        elif path.endswith("/api/report"):
            try:
                self.send(200, period_report(self.path.partition("?")[2]))
            except ValueError:
                self.send(400, {"error": "Niepoprawna data."})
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
        if not action or size > 300_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        self.select_vehicle()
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
