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


def fetch_minutes(entities, kind="max"):
    """Wartość doby (maksimum albo średnia) dla każdej encji ze statystyk długoterminowych HA."""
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
                            "types": [kind]}))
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
            if row.get(kind) is not None:       # +12 h chroni przed przesunięciem daty, gdy kontener działa w UTC
                values[(moment + timedelta(hours=12)).date()] = float(row[kind])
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


DEFAULT_TEMP = "sensor.parcel_locker_sam01bapp_temperatura"   # temperatura na zewnątrz z paczkomatu (historia od 09.2025)
COLD_LIMIT = 18.0                                              # stopnie poniżej tej średniej dobowej liczą się jako "mróz" (jak stopniodni grzania)


def temp_sensor():
    return db.get_setting("heat_temp_sensor", DEFAULT_TEMP)


def temps():
    """Średnia temperatura zewnętrzna na dobę (seria; puste, gdy HA nie ma statystyk). Wynik trzymany 10 minut."""
    hit = _cache.get("temps")
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    series = pd.Series(dtype=float)
    try:
        entity = temp_sensor()
        series = fetch_minutes([entity], "mean")[entity].dropna()
    except Exception as e:  # noqa: BLE001
        print(f"temperatura zewnętrzna: {e!r}", flush=True)
    _cache["temps"] = (time.time(), series)
    return series


def fill_temps(series, days):
    """Temperatura na każdą dobę; braki (np. przed początkiem historii) uzupełnia średnia z tego samego miesiąca."""
    if series.empty:
        return None
    monthly = series.groupby([d.month for d in series.index]).mean()
    return pd.Series({d: float(series[d]) if d in series.index else float(monthly.get(d.month, series.mean())) for d in days})


def daterange(index):
    """Wszystkie doby od początku do końca danych sensorów i do dziś (żeby okresy faktur miały temperaturę)."""
    first = min(index) if len(index) else date.today()
    return [first + timedelta(i) for i in range((max(max(index), date.today()) - first).days + 1)]


def cold(series):
    """Ile stopni poniżej progu w danej dobie (0 w ciepłe dni)."""
    return (COLD_LIMIT - series).clip(lower=0)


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


def _design(rows, data, cold_days):
    """Macierz: [doby, godziny pokoi..., godziny x stopnie poniżej progu] dla każdego okresu; ok = czy sensory mają dane."""
    X, ok = [], []
    for r in rows.itertuples():
        a, b = r.period_start.date(), r.period_end.date()
        days = (b - a).days + 1
        part = data.loc[(data.index >= a) & (data.index <= b)]
        ok.append(bool(len(part) >= 0.5 * days))      # brak danych sensorów w okresie to brak wiedzy, nie zero godzin
        extra = 0.0
        if cold_days is not None:
            span = [a + timedelta(i) for i in range(days)]
            extra = float(cold_days.reindex(span).fillna(0.0).sum())
        X.append([days] + [float(part[r2].sum()) if r2 in part else 0.0 for r2 in ROOMS] + [extra])
    return np.array(X, dtype=float), ok


def _nnls(X, y, w):
    """Ważone najmniejsze kwadraty z nieujemnymi współczynnikami (kolumny z minusem odpadają)."""
    active = list(range(X.shape[1]))
    while active:
        coef, *_ = np.linalg.lstsq(X[:, active] * w[:, None], y * w, rcond=None)
        if (coef >= 0).all():
            full = np.zeros(X.shape[1])
            full[active] = coef
            return full
        active.pop(int(np.argmin(coef)))
    return np.zeros(X.shape[1])


def calibrate(bills, data):
    """Dopasowanie modelu do faktur (błąd liczony względnie, więc lato liczy się tak samo jak zima).
    Zużycie doby = baza + c x stopnie poniżej progu (straty ciepła, niezależne od pokoi) + suma godzin grzania x współczynnik pokoju."""
    rows = gas_samples(bills)
    if rows.empty or data.empty:
        return None
    series = temps()
    cold_days = None
    if len(series) >= 60:
        cold_days = cold(fill_temps(series, daterange(data.index)))
    X, ok = _design(rows, data, cold_days)
    y = rows["consumption"].to_numpy(dtype=float)
    use = np.array(ok)
    if use.sum() < 3:
        return None
    w = 1.0 / np.maximum(y, 100.0)
    n = len(ROOMS)
    detailed = use.sum() >= MIN_SAMPLES_ROOMS
    with_cold = cold_days is not None and use.sum() >= MIN_SAMPLES_ROOMS
    cols = list(range(n + 2)) if with_cold else list(range(n + 1))
    Xu, yu, wu = X[use][:, cols], y[use], w[use]
    # wspólny współczynnik dla wszystkich pokoi (zawsze wyznaczalny, nawet przy kilku fakturach)
    flat = np.column_stack([Xu[:, 0], Xu[:, 1:n + 1].sum(axis=1)] + ([Xu[:, n + 1]] if with_cold else []))
    small = _nnls(flat, yu, wu)
    coef = np.array([small[0]] + [small[1]] * n + ([small[2]] if with_cold else []))
    if detailed:
        # osobne współczynniki pokoi, ale ściągane do wspólnego: pokoje grzeją się razem i dane same by je rozjechały
        scale = 0.5 * np.sqrt(np.mean((Xu[:, 1:n + 1] * wu[:, None]) ** 2, axis=0))
        pen = np.zeros((n, Xu.shape[1]))
        for i in range(n):
            pen[i, 1 + i] = scale[i]
        A = np.vstack([Xu * wu[:, None], pen])
        b = np.concatenate([yu * wu, scale * small[1]])
        active = list(range(Xu.shape[1]))
        while active:
            sol, *_ = np.linalg.lstsq(A[:, active], b, rcond=None)
            if (sol >= 0).all():
                coef = np.zeros(Xu.shape[1])
                coef[active] = sol
                break
            active.pop(int(np.argmin(sol)))
    full = np.zeros(n + 2)
    full[cols] = coef
    predicted = X @ full
    samples = []
    for r, p, good in zip(rows.itertuples(), predicted, ok):
        samples.append({"label": f"{r.period_start:%d.%m.%y}–{r.period_end:%d.%m.%y}", "invoice": float(r.consumption),
                        "model": float(p), "used": bool(good),
                        "amount": None if pd.isna(r.amount_gross) else float(r.amount_gross), "period_end": r.period_end})
    used = [s for s in samples if s["used"]]
    error = (sum(abs(s["model"] - s["invoice"]) for s in used) / sum(s["invoice"] for s in used)) if used else None
    return {"base_day": float(full[0]), "rooms": {r: float(c) for r, c in zip(ROOMS, full[1:n + 1])},
            "cold": float(full[n + 1]), "with_cold": bool(with_cold), "temp_days": 0 if cold_days is None else len(series),
            "samples": samples, "error": error, "detailed": bool(detailed), "count": int(use.sum())}


def prices(bills):
    """(zł za kWh zmienne, opłaty stałe zł/mies.) brutto z najnowszych faktur gazowych; None, gdy brak cen."""
    with db.conn() as c:
        fc = stats.forecast(c, bills, "gaz", 1.0)
    if fc and (fc["per_kwh"] or fc["fixed_month"]):
        return fc["per_kwh"], fc["fixed_month"]
    return None, 0.0


def current_cold():
    """Stopnie poniżej progu teraz (z aktualnego odczytu temperatury); 0, gdy nie ma odczytu."""
    try:
        return max(0.0, COLD_LIMIT - float(_call(f"states/{temp_sensor()}")["state"]))
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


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
    series = temps()
    cold_days = cold(fill_temps(series, daterange(data.index))) if cal["with_cold"] and not series.empty else None
    cold_now = current_cold() if cal["with_cold"] else 0.0

    def day_rooms(row, cold_day=0.0):
        return {r: float(row.get(r, 0.0)) * cal["rooms"][r] for r in ROOMS}

    def cost(kwh, days):
        return None if price is None else kwh * price + fixed * days / stats.DAYS_PER_MONTH

    def span(first):
        part = data.loc[(data.index >= first) & (data.index < today)]
        rooms = {r: 0.0 for r in ROOMS}
        for d, row in part.iterrows():
            for r, v in day_rooms(row).items():
                rooms[r] += v
        for r, v in day_rooms(now_h).items():
            rooms[r] += v
        days = (today - first).days + 1
        frost = 0.0
        if cold_days is not None:
            frost = cal["cold"] * (float(cold_days.reindex([first + timedelta(i) for i in range(days - 1)]).fillna(0.0).sum()) + cold_now)
        total = sum(rooms.values()) + cal["base_day"] * days + frost
        return {"kwh": total, "cost": cost(total, days), "days": days, "rooms": rooms,
                "room_cost": {r: None if price is None else v * price for r, v in rooms.items()}}

    day_r = day_rooms(now_h)
    part_day = (datetime.now().hour * 60 + datetime.now().minute) / 1440
    day_kwh = sum(day_r.values()) + (cal["base_day"] + cal["cold"] * cold_now) * part_day
    out = {"cal": cal, "price": price, "fixed": fixed,
           "today": {"kwh": day_kwh, "cost": None if price is None else day_kwh * price, "rooms": day_r}}
    out["month"] = span(today.replace(day=1))
    last_end = max((s["period_end"] for s in cal["samples"]), default=None)
    if last_end is not None and last_end.date() < today:
        first = last_end.date() + timedelta(days=1)
        out["since"] = {**span(first), "date": first.isoformat()}
    recent = span(today - timedelta(days=30))
    rate = recent["kwh"] / max(1, recent["days"])
    month_days = pd.Period(today, "M").days_in_month
    total = out["month"]["kwh"] + rate * (month_days - today.day)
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
