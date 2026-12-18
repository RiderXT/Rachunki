"""Deklarowane miesięczne kwoty na prąd, gaz, wodę i paliwo, ostrzeżenia i powiadomienia na telefon przez HA.
Ostrzegamy, gdy: szacunek miesięczny przekracza deklarowaną kwotę; stan konta u dostawcy i wpłaty z 3 miesięcy
nie pokryją przewidywanych opłat; ostatnie 3 miesiące są dużo droższe niż rok wcześniej."""
import json
import os
import time
import urllib.request
from datetime import datetime

import pandas as pd

from app import accounts, db, fuel, meter, stats

NAMES = {"prad": "Prąd", "gaz": "Gaz", "woda": "Woda", "paliwo": "Paliwo"}
AHEAD = 3


def config():
    return {"yoy": 25, "notify": "", **db.get_setting("budget", {})}


def declared(utility):
    """Kwota wpisana w limitach; dla prądu i gazu domyślnie comiesięczna wpłata do dostawcy."""
    value = config().get(utility)
    if value:
        return float(value)
    rule = accounts.rule(utility) if utility in accounts.NAMES else None
    return float(rule["amount"]) if rule else None


def fuel_monthly():
    """Miesięczna kwota na paliwo do planu: zadeklarowana, a bez niej średnia z Tankowań."""
    return declared("paliwo") or fuel.average() or 0.0


def save(values, yoy, notify):
    if any(v is not None and v < 0 for v in values.values()) or not 5 <= yoy <= 300:
        raise ValueError("Kwoty nie mogą być ujemne, a próg wzrostu musi być z zakresu 5–300%.")
    if notify and not notify.replace("_", "").isalnum():
        raise ValueError("Nie ma takiego telefonu.")
    if values.get("paliwo") != config().get("paliwo"):
        fuel.set_limit(values.get("paliwo"))
    db.set_setting("budget", {**values, "yoy": yoy, "notify": notify})


def _months(bills, utility):
    """Koszt w kolejnych w pełni pokrytych miesiącach {Period: zł}."""
    ub = bills[bills["utility"] == utility]
    if ub.empty:
        return {}
    daily = stats.daily_costs(ub)
    cost = daily.groupby(daily["date"].dt.to_period("M"))["cost"].sum()
    return {m: float(cost[m]) for m in stats.complete_months(ub) if m in cost.index}


def outlook(bills, today=None):
    """Dla każdej kategorii: deklaracja, szacunek miesięczny i (dla mediów) przewidywane opłaty w 3 miesiące."""
    today = pd.Timestamp(today or datetime.now())
    out = {}
    for u in ("prad", "gaz", "woda"):
        months = _months(bills, u) if not bills.empty else {}
        if not months:
            out[u] = {"declared": declared(u), "month": None, "ahead": None, "recent": None}
            continue
        last = sorted(months)[-12:]
        average = sum(months[m] for m in last) / len(last)
        pairs = [(months[m], months[m - 12]) for m in sorted(months)[-AHEAD:] if m - 12 in months]
        recent = (sum(a for a, _ in pairs), sum(b for _, b in pairs)) if len(pairs) == AHEAD else None
        trend = min(2.0, max(0.5, recent[0] / recent[1])) if recent and recent[1] > 0 else 1.0
        current = today.to_period("M")
        ahead = sum(months[m - 12] * trend if m - 12 in months else average
                    for m in (current + i for i in range(1, AHEAD + 1)))
        month = average
        if u == "prad":
            now = meter.estimate(bills).get("month")
            if now and now.get("cost") is not None:
                month = float(now["cost"])
        out[u] = {"declared": declared(u), "month": month, "ahead": ahead, "recent": recent}
    out["paliwo"] = {"declared": declared("paliwo"), "month": fuel.average(), "ahead": None, "recent": None}
    return out


def alerts(bills, today=None):
    """Lista (klucz, treść)."""
    found, threshold = [], config()["yoy"]
    for u, o in outlook(bills, today).items():
        name, plan = NAMES[u], o["declared"]
        if plan and o["month"] and o["month"] > plan + 0.5:
            found.append((f"{u}:over", f"{name}: szacunek {o['month']:.0f} zł miesięcznie przekracza "
                                       f"deklarowane {plan:.0f} zł."))
        if plan and u in accounts.NAMES and o["ahead"]:
            state = accounts.state(bills, u, today)
            if state:
                missing = o["ahead"] - state["balance"] - AHEAD * plan
                if missing > 1:
                    found.append((f"{u}:short", f"{name}: za 3 miesiące zabraknie ok. {missing:.0f} zł (opłaty ok. "
                                                f"{o['ahead']:.0f} zł, na koncie {state['balance']:.0f} zł, wpłaty "
                                                f"3 × {plan:.0f} zł)."))
        if o["recent"] and o["recent"][1] > 0:
            now, old = o["recent"]
            if now / old - 1 >= threshold / 100:
                found.append((f"{u}:yoy", f"{name}: ostatnie 3 miesiące droższe o {(now / old - 1) * 100:.0f}% niż "
                                          f"rok wcześniej ({now:.0f} zł wobec {old:.0f} zł)."))
    plan = declared("paliwo")
    status = fuel.month_status(plan, pd.Timestamp(today or datetime.now()).date())
    if plan and status["enough"] is False:
        found.append(("paliwo:short", f"Paliwo: {fuel.status_text(status)} (limit {plan:.0f} zł miesięcznie)."))
    return found


# ---------- Home Assistant ----------
def _call(path, body=None):
    request = urllib.request.Request(
        os.environ.get("HA_API_URL", "http://supervisor/core/api/") + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def services():
    """Telefony z aplikacją mobilną HA."""
    try:
        for domain in _call("services"):
            if domain["domain"] == "notify":
                return sorted(s for s in domain["services"] if s.startswith("mobile_app_"))
    except (OSError, ValueError, KeyError) as e:
        print(f"Nie pobrano listy telefonów: {e}", flush=True)
    return []


def send(text):
    service = config()["notify"]
    if not service:
        raise ValueError("Najpierw wybierz telefon i zapisz.")
    try:
        _call(f"services/notify/{service}", {"title": "Rachunki", "message": text, "data": {"url": "/dashboard-aplikacje/rachunki", "clickAction": "/dashboard-aplikacje/rachunki"}})
    except (OSError, ValueError) as e:
        raise ValueError(f"Home Assistant nie przyjął powiadomienia: {e}")


def check(bills, now=None, sender=send):
    """Wysyła nowe ostrzeżenia; to samo najwyżej raz w miesiącu, tylko w godzinach 9-21."""
    now = now or datetime.now()
    if not config()["notify"] or not 9 <= now.hour < 21:
        return
    month, sent = now.strftime("%Y-%m"), db.get_setting("budget_sent", {})
    for key, text in alerts(bills, now):
        if sent.get(key) == month:
            continue
        try:
            sender(text)
        except ValueError as e:
            print(e, flush=True)
            return
        sent[key] = month
        db.set_setting("budget_sent", sent)


def loop(load_bills, interval=1800):
    while True:
        time.sleep(60)
        try:
            check(load_bills())
        except Exception as e:  # pętla nie może paść przez pojedynczy błąd
            print(f"Sprawdzenie limitów nieudane: {e!r}", flush=True)
        time.sleep(interval)
