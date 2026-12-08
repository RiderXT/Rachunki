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


def save(value, day, today=None):
    today = today or date.today()
    if not value:
        return db.set_setting("savings_box", None)
    if value < 0 or not 1 <= day <= 31:
        raise ValueError("Podaj kwotę skarbonki i dzień miesiąca (1–31).")
    old = get()
    db.set_setting("savings_box", {"amount": value, "day": day,
                                   "since": old["since"] if old else today.strftime("%Y-%m")})
