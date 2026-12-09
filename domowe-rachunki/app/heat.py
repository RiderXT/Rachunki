"""Gaz z minut grzania w domu. Prawdą są faktury (kWh, ceny, opłaty stałe); sensory Home Assistant z czasem
grzania każdego pokoju służą tylko do rozłożenia zużycia z faktur na dni i pokoje.
Model: kWh w okresie = baza na dobę (ciepła woda, kuchnia) x dni + suma (współczynnik pokoju x godziny grzania)."""
import json
import os
import time
import urllib.request
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from app import db, stats

ROOMS = {"salon": "Salon", "lazienka": "Łazienka", "pokoj_kasi": "Pokój Kasi",
         "sypialnia": "Sypialnia", "pokoj_tomka": "Pokój Tomka"}
DAILY = "sensor.ogrzewanie_dzisiaj_{}"       # minuty grzania od północy; maksimum doby = suma doby
FURNACE = "sensor.piec_dzisiaj"              # godziny pracy pieca od północy (dla porównania)
MIN_SAMPLES_ROOMS = 8                        # tyle okresów potrzeba, by dopasować osobny współczynnik każdego pokoju
_cache = {}


def _call(path, body=None):
    request = urllib.request.Request(
        os.environ.get("HA_API_URL", "http://supervisor/core/api/") + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def fetch_minutes(entities):
    """Minuty grzania na dobę dla każdej encji (maksimum z doby, ze statystyk długoterminowych HA)."""
    import websocket
    token = os.environ["SUPERVISOR_TOKEN"]
    ws = websocket.create_connection(os.environ.get("HA_WS_URL", "ws://supervisor/core/websocket"), timeout=20)
    try:
        ws.recv()
        ws.send(json.dumps({"type": "auth", "access_token": token}))
        if json.loads(ws.recv()).get("type") != "auth_ok":
            raise ValueError("Home Assistant odrzucił połączenie.")
        ws.send(json.dumps({"id": 1, "type": "recorder/statistics_during_period", "period": "day",
                            "start_time": "2020-01-01T00:00:00+00:00", "statistic_ids": list(entities),
                            "types": ["max"]}))
        reply = json.loads(ws.recv())
    finally:
        ws.close()
    if not reply.get("success"):
        raise ValueError("Home Assistant nie zwrócił statystyk.")
    frame = {}
    for entity in entities:
        values = {}
        for row in reply["result"].get(entity, []):
            start = row["start"]
            moment = datetime.fromtimestamp(start / 1000) if isinstance(start, (int, float)) else datetime.fromisoformat(start)
            if row.get("max") is not None:       # +12 h chroni przed przesunięciem daty, gdy kontener działa w UTC
                values[(moment + timedelta(hours=12)).date()] = float(row["max"])
        frame[entity] = pd.Series(values, dtype=float)
    return pd.DataFrame(frame).sort_index()


def hours():
    """(godziny grzania na dobę w pokojach: kolumny = klucze pokoi, błąd). Wynik trzymany 10 minut."""
    hit = _cache.get("hours")
    if hit and time.time() - hit[0] < 600:
        return hit[1], hit[2]
    data, error = pd.DataFrame(), None
    try:
        raw = fetch_minutes([DAILY.format(r) for r in ROOMS])
        data = (raw / 60.0).rename(columns={DAILY.format(r): r for r in ROOMS})
        if data.empty:
            error = "Home Assistant nie ma statystyk czasu grzania."
    except Exception as e:  # noqa: BLE001  (brak HA nie może zatrzymać aplikacji)
        print(f"ogrzewanie: {e!r}", flush=True)
        error = "Nie udało się pobrać czasu grzania z Home Assistant."
    _cache["hours"] = (time.time(), data, error)
    return data, error


def today_hours():
    """Godziny grzania od północy (aktualne stany sensorów); brakujące pokoje liczone jako 0."""
    out = {}
    for room in ROOMS:
        try:
            out[room] = float(_call(f"states/{DAILY.format(room)}")["state"]) / 60.0
        except (OSError, ValueError, KeyError, TypeError):
            out[room] = 0.0
    return out


def gas_samples(bills):
    """Okresy faktur gazowych z zużyciem w kWh."""
    g = bills[(bills["utility"] == "gaz") & (bills["consumption"] > 0) & bills["period_start"].notna()
              & bills["period_end"].notna()]
    return g[g["period_end"] >= g["period_start"]].sort_values("period_start")


def _design(rows, data):
    """Macierz: [doby, godziny pokoju 1..n] dla każdego okresu i lista okresów bez pokrycia danymi."""
    X, ok = [], []
    for r in rows.itertuples():
        a, b = r.period_start.date(), r.period_end.date()
        days = (b - a).days + 1
        part = data.loc[(data.index >= a) & (data.index <= b)]
        covered = len(part) >= 0.8 * days or part.sum().sum() > 0
        # brak danych sensorów w całym okresie to nie zero godzin, tylko brak wiedzy
        ok.append(bool(covered and len(part) >= 0.5 * days))
        X.append([days] + [float(part[r2].sum()) if r2 in part else 0.0 for r2 in ROOMS])
    return np.array(X, dtype=float), ok


def _nnls(X, y):
    """Najmniejsze kwadraty z nieujemnymi współczynnikami (odrzucamy kolumny, którym wychodzi minus)."""
    active = list(range(X.shape[1]))
    while active:
        coef, *_ = np.linalg.lstsq(X[:, active], y, rcond=None)
        if (coef >= 0).all():
            full = np.zeros(X.shape[1])
            full[active] = coef
            return full
        active.pop(int(np.argmin(coef)))
    return np.zeros(X.shape[1])


def calibrate(bills, data):
    """Dopasowanie modelu do faktur. Zwraca słownik z bazą, współczynnikami pokoi i porównaniem okresów."""
    rows = gas_samples(bills)
    if rows.empty or data.empty:
        return None
    X, ok = _design(rows, data)
    y = rows["consumption"].to_numpy(dtype=float)
    use = np.array(ok)
    if use.sum() < 3:
        return None
    detailed = use.sum() >= MIN_SAMPLES_ROOMS
    if detailed:
        coef = _nnls(X[use], y[use])
    else:
        # za mało okresów na osobne współczynniki: jeden wspólny dla wszystkich pokoi
        flat = np.column_stack([X[use][:, 0], X[use][:, 1:].sum(axis=1)])
        small = _nnls(flat, y[use])
        coef = np.array([small[0]] + [small[1]] * len(ROOMS))
    predicted = X @ coef
    samples = []
    for r, p, good in zip(rows.itertuples(), predicted, ok):
        samples.append({"label": f"{r.period_start:%d.%m.%y}–{r.period_end:%d.%m.%y}", "invoice": float(r.consumption),
                        "model": float(p), "used": bool(good), "amount": None if pd.isna(r.amount_gross) else float(r.amount_gross),
                        "period_end": r.period_end})
    used = [s for s in samples if s["used"]]
    error = (sum(abs(s["model"] - s["invoice"]) for s in used) / sum(s["invoice"] for s in used)) if used else None
    return {"base_day": float(coef[0]), "rooms": {r: float(c) for r, c in zip(ROOMS, coef[1:])},
            "samples": samples, "error": error, "detailed": bool(detailed), "count": int(use.sum())}


def prices(bills):
    """(zł za kWh zmienne, opłaty stałe zł/mies.) brutto z najnowszych faktur gazowych; None, gdy brak cen."""
    with db.conn() as c:
        fc = stats.forecast(c, bills, "gaz", 1.0)
    if fc and (fc["per_kwh"] or fc["fixed_month"]):
        return fc["per_kwh"], fc["fixed_month"]
    return None, 0.0


def estimate(bills, today=None):
    """Zużycie i koszt gazu: dziś, w tym miesiącu i od ostatniej faktury, razem z podziałem na pokoje."""
    data, error = hours()
    if error:
        return {"error": error}
    cal = calibrate(bills, data)
    if not cal:
        return {"error": "Za mało faktur gazowych z okresem i zużyciem w kWh, by dopasować model."}
    today = today or date.today()
    price, fixed = prices(bills)
    now_h = today_hours()

    def room_kwh(frame):
        return {r: cal["rooms"][r] * float(frame[r].sum()) if r in frame else 0.0 for r in ROOMS}

    def cost(kwh, days):
        return None if price is None else kwh * price + fixed * days / stats.DAYS_PER_MONTH

    def span(first, days_until):
        part = data.loc[(data.index >= first) & (data.index < today)]
        rooms = room_kwh(part)
        for r in ROOMS:
            rooms[r] += cal["rooms"][r] * now_h[r]
        days = (today - first).days + 1
        base = cal["base_day"] * days
        total = sum(rooms.values()) + base
        return {"kwh": total, "cost": cost(total, days), "days": days, "rooms": rooms,
                "room_cost": {r: None if price is None else v * price for r, v in rooms.items()}}

    day_rooms = {r: cal["rooms"][r] * now_h[r] for r in ROOMS}
    day_kwh = sum(day_rooms.values()) + cal["base_day"] * (datetime.now().hour * 60 + datetime.now().minute) / 1440
    out = {"cal": cal, "price": price, "fixed": fixed,
           "today": {"kwh": day_kwh, "cost": None if price is None else day_kwh * price, "rooms": day_rooms}}
    out["month"] = span(today.replace(day=1), 0)
    last_end = max((s["period_end"] for s in cal["samples"]), default=None)
    if last_end is not None and last_end.date() < today:
        out["since"] = {**span(last_end.date() + timedelta(days=1), 0), "date": (last_end.date() + timedelta(days=1)).isoformat()}
    past = data.loc[(data.index >= today - timedelta(days=30)) & (data.index < today)]
    rate = (sum(room_kwh(past).values()) + cal["base_day"] * len(past)) / max(1, len(past))
    month_days = pd.Period(today, "M").days_in_month
    rest = month_days - today.day
    total = out["month"]["kwh"] + rate * rest
    out["month"]["forecast_kwh"] = total
    out["month"]["forecast_cost"] = cost(total, month_days)
    return out


# ---------- sensory w Home Assistant ----------
SENSORS = {
    "rachunki_gaz_dzisiaj_kwh": ("Gaz dzisiaj", "kWh", "mdi:fire", lambda e: e["today"]["kwh"]),
    "rachunki_gaz_dzisiaj_zl": ("Gaz dzisiaj koszt", "zł", "mdi:cash", lambda e: e["today"]["cost"]),
    "rachunki_gaz_miesiac_kwh": ("Gaz w tym miesiącu", "kWh", "mdi:fire", lambda e: e["month"]["kwh"]),
    "rachunki_gaz_miesiac_zl": ("Gaz w tym miesiącu koszt", "zł", "mdi:cash", lambda e: e["month"]["cost"]),
    "rachunki_gaz_prognoza_miesiaca_zl": ("Gaz prognoza miesiąca", "zł", "mdi:cash-clock",
                                          lambda e: e["month"]["forecast_cost"]),
    "rachunki_gaz_od_faktury_zl": ("Gaz od ostatniej faktury koszt", "zł", "mdi:cash-register",
                                   lambda e: e.get("since", {}).get("cost")),
}


def push(bills):
    """Wysyła szacunki gazu do Home Assistant jako sensory sensor.rachunki_gaz_*."""
    e = estimate(bills)
    if "error" in e:
        print(f"gaz: {e['error']}", flush=True)
        return
    sent = {}
    for key, (name, unit, icon, getter) in SENSORS.items():
        try:
            value = getter(e)
        except (KeyError, TypeError):
            value = None
        if value is None:
            continue
        _call(f"states/sensor.{key}", {"state": round(float(value), 2), "attributes": {
            "friendly_name": name, "unit_of_measurement": unit, "icon": icon, "state_class": "measurement"}})
        sent[key] = value
    for room, label in ROOMS.items():
        _call(f"states/sensor.rachunki_gaz_{room}_miesiac_zl", {
            "state": round(float(e["month"]["room_cost"].get(room) or 0.0), 2),
            "attributes": {"friendly_name": f"Gaz {label} w tym miesiącu", "unit_of_measurement": "zł",
                           "icon": "mdi:radiator", "state_class": "measurement",
                           "kwh": round(e["month"]["rooms"].get(room, 0.0), 1)}})
    _call("states/sensor.rachunki_gaz_cena_kwh", {"state": round(e["price"] or 0.0, 4), "attributes": {
        "friendly_name": "Gaz cena zmienna", "unit_of_measurement": "zł/kWh", "icon": "mdi:currency-usd",
        "fixed_month": round(e["fixed"], 2), "model_error_percent": None if e["cal"]["error"] is None else round(e["cal"]["error"] * 100, 1)}})


def loop(load_bills, interval=600):
    """W tle co 10 minut odświeża sensory (stany wysyłane przez API znikają po restarcie HA)."""
    while True:
        time.sleep(90)
        try:
            push(load_bills())
        except Exception as e:  # pętla nie może paść przez pojedynczy błąd
            print(f"Sensory gazu nieudane: {e!r}", flush=True)
        time.sleep(interval)
