"""Skarbonka: stała kwota odkładana co miesiąc na osobne konto. Nie ma związku z mediami ani innymi wydatkami,
ale jest pozycją w płatnościach i w stałych wydatkach."""
from datetime import date

import pandas as pd

from app import db


def get():
    """{amount, day, since} albo None, gdy skarbonka jest wyłączona."""
    cfg = db.get_setting("savings_box", None)
    return cfg if cfg and cfg.get("amount") else None


def amount():
    cfg = get()
    return float(cfg["amount"]) if cfg else 0.0


def in_month(month):
    """(data, kwota) w miesiącu albo None; nie sięga przed włączenie skarbonki."""
    cfg = get()
    if not cfg or month < pd.Period(cfg["since"], "M"):
        return None
    return date(month.year, month.month, min(cfg["day"], month.days_in_month)), float(cfg["amount"])


def start():
    cfg = get()
    return (cfg.get("from") or cfg["since"] + "-01") if cfg else None


def deposits(today=None):
    """Daty comiesięcznych odłożeń od daty początkowej do dziś."""
    cfg, today = get(), today or date.today()
    if not cfg:
        return []
    first = date.fromisoformat(start())
    months = pd.period_range(pd.Period(first, "M"), pd.Period(today, "M"), freq="M") if first <= today else []
    days = [date(m.year, m.month, min(cfg["day"], m.days_in_month)) for m in months]
    return [d for d in days if first <= d <= today]


def balance(today=None):
    return len(deposits(today)) * amount()


def save(value, day, since=None, today=None):
    today = today or date.today()
    if not value:
        return db.set_setting("savings_box", None)
    if value < 0 or not 1 <= day <= 31:
        raise ValueError("Podaj kwotę skarbonki i dzień miesiąca (1–31).")
    if since and not "2000-01-01" <= since <= today.isoformat():
        raise ValueError("Data „liczona od” nie może być z przyszłości.")
    old = get()
    db.set_setting("savings_box", {"amount": value, "day": day, "from": since or (start() if old else today.isoformat()),
                                   "since": old["since"] if old else today.strftime("%Y-%m")})   # od kiedy w płatnościach
