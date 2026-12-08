"""Prąd z licznika w domu (sensor Home Assistant). Sensor nie jest zgodny co do kWh z licznikiem Enei,
więc liczymy współczynnik korekty z okresów faktur i z ręcznie spisanych odczytów licznika zewnętrznego."""
import json
import os
import time
from datetime import date, datetime, timedelta

import pandas as pd

from app import db, stats

DEFAULT_SENSOR = "sensor.zamel_mew_01_electricity_meter_total_forward_active_energy"
SANE = (0.7, 1.3)           # poza tym zakresem to raczej błąd danych niż różnica liczników
MIN_KWH = 20                # krótsze odcinki dają zbyt niedokładny współczynnik
_cache = {}


def sensor():
    return db.get_setting("power_sensor", DEFAULT_SENSOR)


def fetch(entity):
    """Zużycie narastająco na koniec każdego dnia ze statystyk długoterminowych HA (nie giną po 10 dniach)."""
    import websocket
    token = os.environ["SUPERVISOR_TOKEN"]
    ws = websocket.create_connection(os.environ.get("HA_WS_URL", "ws://supervisor/core/websocket"), timeout=10)
    try:
        ws.recv()
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(ws.recv()).get("type") != "auth_ok":
            raise ValueError("Home Assistant odrzucił połączenie.")
        ws.send(json.dumps({"id": 1, "type": "recorder/statistics_during_period", "period": "day",
                            "start_time": "2020-01-01T00:00:00+00:00", "statistic_ids": [entity],
                            "types": ["sum"], "units": {"energy": "kWh"}}))
        reply = json.loads(ws.recv())
    finally:
        ws.close()
    if not reply.get("success"):
        raise ValueError("Home Assistant nie zwrócił statystyk.")
    values = {}
    for row in reply["result"].get(entity, []):
        start = row["start"]
        moment = datetime.fromtimestamp(start / 1000) if isinstance(start, (int, float)) else datetime.fromisoformat(start)
        # początek doby w strefie HA; +12 h chroni przed przesunięciem daty, gdy kontener działa w UTC
        if row.get("sum") is not None:
            values[(moment + timedelta(hours=12)).date()] = float(row["sum"])
    return pd.Series(values, dtype=float).sort_index()


def series():
    """(seria dzienna, komunikat błędu). Wynik trzymany 5 minut."""
    entity = sensor()
    hit = _cache.get(entity)
    if hit and time.time() - hit[0] < (300 if hit[2] is None else 60):
        return hit[1], hit[2]
    data, error = pd.Series(dtype=float), None
    try:
        data = fetch(entity)
        if data.empty:
            error = f"Home Assistant nie ma statystyk dla {entity}."
    except Exception as e:  # noqa: BLE001  (brak HA nie może zatrzymać aplikacji)
        print(f"licznik: {e!r}", flush=True)
        error = "Nie udało się pobrać danych licznika z Home Assistant."
    _cache[entity] = (time.time(), data, error)
    return data, error


def at(data, day):
    """Stan narastający na koniec dnia; dopuszcza 2 dni luki. None, gdy brak danych."""
    for back in range(3):
        value = data.get(day - timedelta(days=back))
        if value is not None:
            return float(value)
    return None


def readings():
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT id, date, kwh FROM readings ORDER BY date")]


def add_reading(day, kwh):
    if not day or not kwh or kwh <= 0:
        raise ValueError("Podaj datę i stan licznika.")
    with db.conn() as c:
        c.execute("INSERT OR REPLACE INTO readings (date, kwh) VALUES (?,?)", [day, kwh])


def delete_reading(reading_id):
    with db.conn() as c:
        c.execute("DELETE FROM readings WHERE id=?", [reading_id])


def samples(bills, data):
    """Odcinki, na których znamy zużycie wg Enei i wg sensora."""
    out = []

    def add(label, official, start, end):
        a, b = at(data, start), at(data, end)
        if a is None or b is None or b - a < MIN_KWH or official <= 0:
            return
        ratio = official / (b - a)
        out.append({"label": label, "official": official, "sensor": b - a, "ratio": ratio,
                    "used": SANE[0] <= ratio <= SANE[1]})

    power = bills[(bills["utility"] == "prad") & (bills["consumption"] > 0) & bills["period_start"].notna()
                  & bills["period_end"].notna()]
    for r in power.itertuples():
        start, end = r.period_start.date() - timedelta(days=1), r.period_end.date()
        add(f"faktura {r.period_start:%d.%m.%y}–{r.period_end:%d.%m.%y}", float(r.consumption), start, end)
    points = readings()
    for first, second in zip(points, points[1:]):
        a, b = date.fromisoformat(first["date"]), date.fromisoformat(second["date"])
        add(f"odczyty {a:%d.%m.%y}–{b:%d.%m.%y}", second["kwh"] - first["kwh"], a, b)
    return out


def factor(found):
    used = [s for s in found if s["used"]]
    if not used:
        return 1.0, False
    return sum(s["official"] for s in used) / sum(s["sensor"] for s in used), True


def prices(bills):
    """(zł za kWh, opłaty stałe zł/mies.) brutto z najnowszych faktur."""
    with db.conn() as c:
        fc = stats.forecast(c, bills, "prad", 1.0)
    if fc and fc["per_kwh"]:
        return fc["per_kwh"], fc["fixed_month"]
    recent = bills[(bills["utility"] == "prad") & (bills["consumption"] > 0) & bills["amount_gross"].notna()]
    recent = recent.sort_values("issue_date").tail(3)
    if recent.empty:
        return None, 0.0
    return float(recent["amount_gross"].sum() / recent["consumption"].sum()), 0.0


def estimate(bills, today=None):
    """Zużycie i koszt od ostatniej faktury oraz w bieżącym miesiącu. {'error': ...}, gdy nie da się policzyć."""
    data, error = series()
    if error:
        return {"error": error}
    today = today or date.today()
    found = samples(bills, data)
    k, calibrated = factor(found)
    price, fixed = prices(bills)
    now = float(data.iloc[-1])
    out = {"factor": k, "calibrated": calibrated, "price": price, "fixed": fixed, "samples": found,
           "first": data.index[0].isoformat(), "last": data.index[-1].isoformat()}
    cost = lambda kwh, days: None if price is None else kwh * price + fixed * days / stats.DAYS_PER_MONTH  # noqa: E731

    power = bills[(bills["utility"] == "prad") & bills["period_end"].notna()]
    if not power.empty:
        end = power["period_end"].max().date()
        base = at(data, end)
        if base is not None and end <= today:
            kwh = max(0.0, now - base) * k
            out["since"] = {"date": end.isoformat(), "kwh": kwh, "cost": cost(kwh, (today - end).days)}

    month = pd.Period(today, "M")
    before = at(data, month.start_time.date() - timedelta(days=1))
    past = at(data, today - timedelta(days=31))
    rate = (at(data, today - timedelta(days=1)) or now) - past if past is not None else None
    if before is not None:
        used = max(0.0, now - before) * k
        daily = rate / 30 * k if rate is not None else used / max(1, today.day)
        total = used + daily * (month.days_in_month - today.day)
        out["month"] = {"used": used, "kwh": total, "cost": None if price is None else total * price + fixed}
    return out
