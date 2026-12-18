"""Przypomnienia (po przebiegu i/lub dacie) i powiadomienia przez Home Assistant."""
import calendar
import json
import os
import urllib.request
from datetime import date, datetime

API = "http://supervisor/core/api/"


def add_months(d, months):
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def status(r, odometer, today, km_before, days_before):
    """Zwraca (stan, km do terminu, dni do terminu); stan: due, soon albo ok."""
    km = r["due_odo"] - odometer if r["due_odo"] else None
    days = (date.fromisoformat(r["due_date"]) - today).days if r["due_date"] else None
    if (km is not None and km <= 0) or (days is not None and days <= 0):
        return "due", km, days
    if (km is not None and km <= km_before) or (days is not None and days <= days_before):
        return "soon", km, days
    return "ok", km, days


def message(r, state, km, days):
    parts = []
    if km is not None:
        parts.append(f"za {km} km ({r['due_odo']} km)" if km > 0 else f"przekroczone o {-km} km")
    if days is not None:
        due = date.fromisoformat(r["due_date"]).strftime("%d.%m.%Y")
        parts.append(f"za {days} dni ({due})" if days > 0 else f"termin {due}")
    return f"{r['name']}: " + ", ".join(parts)


def _call(path, body=None):
    request = urllib.request.Request(
        API + path, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def services():
    """Dostępne usługi powiadomień na telefon (aplikacja mobilna HA)."""
    try:
        for domain in _call("services"):
            if domain["domain"] == "notify":
                return sorted(s for s in domain["services"] if s.startswith("mobile_app_"))
    except (OSError, ValueError) as e:
        print(f"Nie pobrano listy telefonów: {e}")
    return []


def send(service, text):
    if not service or not service.replace("_", "").isalnum():
        raise ValueError("Wybierz telefon w ustawieniach.")
    try:
        _call(f"services/notify/{service}", {"title": "Auto", "message": text, "data": {"url": "/dashboard-tankowania/tankowania", "clickAction": "/dashboard-tankowania/tankowania"}})
    except (OSError, ValueError) as e:
        raise ValueError(f"Home Assistant nie przyjął powiadomienia: {e}")


def check(c, odometer, settings, now=None, sender=send, vehicle=1, prefix=""):
    """Wysyła po jednym powiadomieniu, gdy termin się zbliża i gdy minie. Tylko w godzinach 8-21."""
    now = now or datetime.now()
    if not settings.get("notify") or not 8 <= now.hour < 21:
        return
    for r in [dict(x) for x in c.execute("SELECT * FROM reminders WHERE vehicle_id=?", [vehicle])]:
        state, km, days = status(r, odometer, now.date(), settings["km_before"], settings["days_before"])
        if state == "ok" or r["notified"] == state:
            continue
        try:
            sender(settings["notify"], prefix + message(r, state, km, days))
        except ValueError as e:
            print(e)
            continue
        c.execute("UPDATE reminders SET notified=? WHERE id=?", [state, r["id"]])
