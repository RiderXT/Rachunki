"""Konta u dostawców prądu i gazu. Stan z ostatniej faktury obejmuje wpłaty do dnia jej wystawienia,
więc aktualny stan to: saldo z faktury + wpłaty późniejsze - późniejsze faktury bez podanego salda."""
from datetime import date

import pandas as pd

from app import db, stats, subscriptions

NAMES = {"prad": "Enea", "gaz": "PGNiG"}
FUND = "roczne"          # skarbonka na koszty roczne: te same wpłaty, bez faktur


def rule(utility):
    return db.get_setting(f"deposit_rule_{utility}", None)


def recurring(r, today):
    """Daty wpłat „co miesiąc” od dnia r['from'] do dziś."""
    if not r or not r.get("amount"):
        return []
    start = pd.Timestamp(r["from"])
    out = []
    for month in pd.period_range(start.to_period("M"), today.to_period("M"), freq="M"):
        day = pd.Timestamp(month.year, month.month, min(int(r["day"]), month.days_in_month))
        if start <= day <= today:
            out.append(day)
    return out


def deposits(utility, today=None):
    """Wszystkie wpłaty (ręczne i cykliczne), od najnowszej."""
    today = pd.Timestamp(today or date.today()).normalize()
    with db.conn() as c:
        rows = c.execute("SELECT id, date, amount FROM deposits WHERE utility=?", [utility]).fetchall()
    out = [{"id": r["id"], "date": r["date"], "amount": r["amount"]} for r in rows]
    r = rule(utility)
    out += [{"id": None, "date": d.date().isoformat(), "amount": float(r["amount"])} for d in recurring(r, today)]
    return sorted(out, key=lambda d: d["date"], reverse=True)


def state(bills, utility, today=None):
    """Aktualny stan konta albo None, gdy żadna faktura nie podaje salda."""
    hist = stats.balance_history(bills, utility)
    hist = hist[hist["date"].notna()]
    if hist.empty:
        return None
    last = hist.iloc[-1]
    paid = sum(d["amount"] for d in deposits(utility, today) if pd.Timestamp(d["date"]) > last["date"])
    later = bills[(bills["utility"] == utility) & (bills["issue_date"] > last["date"]) & bills["amount_gross"].notna()]
    charged = float(later["amount_gross"].sum())
    return {"balance": float(last["balance"]) + paid - charged, "invoice_balance": float(last["balance"]),
            "invoice_date": last["date"].date().isoformat(), "invoice_no": last["invoice_no"],
            "paid": paid, "charged": charged}


def add(utility, day, amount):
    if utility not in (*NAMES, FUND) or not amount or amount <= 0:
        raise ValueError("Podaj kwotę wpłaty większą od zera.")
    with db.conn() as c:
        c.execute("INSERT INTO deposits (utility, date, amount) VALUES (?,?,?)", [utility, day, amount])


def delete(deposit_id):
    with db.conn() as c:
        c.execute("DELETE FROM deposits WHERE id=?", [deposit_id])


def set_rule(utility, amount, day, since):
    if utility not in (*NAMES, FUND):
        raise ValueError("Nie ma takiego konta.")
    if not amount:
        return db.set_setting(f"deposit_rule_{utility}", None)
    if amount < 0 or not 1 <= day <= 31 or not since:
        raise ValueError("Podaj kwotę, dzień miesiąca (1–31) i datę, od której liczyć.")
    db.set_setting(f"deposit_rule_{utility}", {"amount": amount, "day": day, "from": since})


def paid_periodic():
    """Koszty roczne oznaczone jako zapłacone: (klucz, data, kwota)."""
    with db.conn() as c:
        rows = c.execute("SELECT item_key, paid_date FROM payment_marks WHERE paid=1 AND item_key LIKE 'per:%'").fetchall()
        amounts = {r["id"]: r["amount"] for r in c.execute("SELECT id, amount FROM subscriptions")}
    return [(r["item_key"], r["paid_date"], float(amounts.get(int(r["item_key"].split(":")[1]), 0))) for r in rows]


def fund(today=None):
    """Odłożone na koszty roczne: stan wpisany ręcznie + późniejsze wpłaty - koszty zapłacone po tym wpisie."""
    base = db.get_setting("periodic_pool", {"amount": 0.0, "as_of": None})
    since, last_id, included = base.get("as_of"), base.get("last_id", 0), set(base.get("paid", []))
    history = deposits(FUND, today)
    new = [d for d in history if not since or d["date"] > since or (d["date"] == since and (d["id"] or 0) > last_id)]
    start = since or min((d["date"] for d in history), default=None)
    spent = sum(a for key, when, a in paid_periodic() if start and when and when >= start and key not in included)
    paid = sum(d["amount"] for d in new)
    return {"balance": float(base["amount"]) + paid - spent, "start": float(base["amount"]), "since": since,
            "paid": paid, "spent": spent}


def set_fund(amount, today=None):
    """Zapisuje, ile jest odłożone teraz (obejmuje dotychczasowe wpłaty i zapłacone koszty)."""
    today = today or date.today()
    with db.conn() as c:
        last_id = c.execute("SELECT COALESCE(MAX(id), 0) AS i FROM deposits").fetchone()["i"]
    db.set_setting("periodic_pool", {"amount": amount, "as_of": today.isoformat(), "last_id": last_id,
                                     "paid": [key for key, _, _ in paid_periodic()]})
