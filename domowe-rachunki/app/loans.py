"""Kredyty i inne zobowiązania ratalne. Dwa rodzaje:
- stały: znana rata i data ostatniej raty, kwota do spłaty maleje o ratę w dniu płatności,
- z odsetkami: kapitał, odsetki naliczone dotąd i oprocentowanie; odsetki przybywają codziennie (kapitał x stopa / 365),
  a rata pokrywa najpierw je, a resztą zmniejsza kapitał. Wartości z banku obowiązują na dzień `as_of`."""
from datetime import date, timedelta

import pandas as pd

from app import db


def pay_date(month, day):
    """Dzień raty w danym miesiącu (31. w krótszym miesiącu to jego ostatni dzień)."""
    return date(month.year, month.month, min(day, month.days_in_month))


def load():
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM loans ORDER BY id")]


def dates_after(start, day, count):
    """Pierwsze `count` dni rat późniejszych niż `start`."""
    month, out = pd.Period(start, "M"), []
    while len(out) < count:
        d = pay_date(month, day)
        if d > start:
            out.append(d)
        month += 1
    return out


def schedule(loan):
    """Raty po dniu as_of: data, kwota, w tym odsetki i kapitał, kapitał po racie."""
    as_of = date.fromisoformat(loan["as_of"])
    out = []
    if loan["kind"] == "fixed":
        end = date.fromisoformat(loan["end_date"])
        count = max(0, (end.year - as_of.year) * 12 + end.month - as_of.month + 1)
        left = loan["remaining"]
        days = [d for d in dates_after(as_of, loan["day"], count) if d <= end]
        for i, d in enumerate(days):
            amount = loan["installment"] if left is None else min(loan["installment"], left)
            if left is not None:
                left -= amount
            out.append({"date": d, "amount": amount, "interest": None, "capital": None, "after": left})
        return out
    capital, interest, last = loan["capital"], loan["interest"], as_of
    first = date.fromisoformat(loan["next_date"])
    days = dates_after(max(as_of, first - timedelta(days=1)), loan["day"], loan["count"])
    for i, d in enumerate(days):
        interest += capital * loan["rate"] / 100 / 365 * (d - last).days
        last = d
        total = capital + interest
        amount = total if i == len(days) - 1 else min(loan["installment"], total)   # ostatnia rata domyka kredyt
        paid_interest = min(interest, amount)
        interest -= paid_interest
        capital = max(0.0, capital - (amount - paid_interest))
        out.append({"date": d, "amount": amount, "interest": paid_interest, "capital": amount - paid_interest,
                    "after": capital})
        if capital + interest < 0.005:
            break
    return out


def state(loan, today=None):
    """Stan na dziś: ile do spłaty, następna rata, ile rat zostało i kiedy koniec."""
    today = today or date.today()
    plan = schedule(loan)
    future = [p for p in plan if p["date"] > today]
    out = {"next": future[0] if future else None, "left": len(future),
           "end": plan[-1]["date"] if plan else None, "capital": None, "interest": None, "interest_left": None}
    if loan["kind"] == "fixed":
        paid = sum(p["amount"] for p in plan if p["date"] <= today)
        out["balance"] = sum(p["amount"] for p in future) if loan["remaining"] is None \
            else max(0.0, loan["remaining"] - paid)
        return out
    capital, interest, last = loan["capital"], loan["interest"], date.fromisoformat(loan["as_of"])
    for p in plan:
        if p["date"] > today:
            break
        interest += capital * loan["rate"] / 100 / 365 * (p["date"] - last).days
        interest -= p["interest"]
        capital, last = p["after"], p["date"]
    interest += capital * loan["rate"] / 100 / 365 * max(0, (today - last).days)
    if not future:
        capital = interest = 0.0
    out.update(capital=capital, interest=interest, balance=capital + interest,
               interest_left=sum(p["interest"] for p in future))
    return out


def in_month(loan, month):
    """Rata przypadająca w miesiącu (data, kwota) albo None. Nie sięga przed dodanie kredytu."""
    d = pay_date(month, loan["day"])
    if d < date.fromisoformat(loan["since"]):
        return None
    if d <= date.fromisoformat(loan["as_of"]):                 # sprzed aktualizacji z banku: sama rata
        return d, loan["installment"]
    match = next((p for p in schedule(loan) if p["date"] == d), None)
    return (d, match["amount"]) if match else None


def monthly_total(today=None):
    """Suma najbliższych rat wszystkich trwających kredytów."""
    return sum(s["next"]["amount"] for s in (state(x, today) for x in load()) if s["next"])


def upcoming(today=None, days=30):
    today = today or date.today()
    out = []
    for loan in load():
        for p in schedule(loan):
            if today <= p["date"] <= today + timedelta(days=days):
                out.append({"date": p["date"], "name": loan["name"], "amount": p["amount"]})
    return out


def save(data, loan_id=None, today=None):
    """Zapis nowego albo edytowanego kredytu; wartości obowiązują na dziś."""
    today = today or date.today()
    if not data["name"]:
        raise ValueError("Podaj nazwę.")
    if not data["installment"] or data["installment"] <= 0:
        raise ValueError("Podaj kwotę raty.")
    row = {"name": data["name"], "kind": data["kind"], "installment": data["installment"], "as_of": today.isoformat(),
           "end_date": None, "remaining": None, "capital": None, "interest": None, "rate": None, "rrso": None,
           "count": None, "next_date": None}
    if data["kind"] == "fixed":
        end = data.get("end_date")
        if not end or date.fromisoformat(end) <= today:
            raise ValueError("Podaj datę ostatniej raty (w przyszłości).")
        if data.get("remaining") is not None and data["remaining"] <= 0:
            raise ValueError("Kwota do spłaty musi być większa od zera.")
        row.update(end_date=end, remaining=data.get("remaining"), day=date.fromisoformat(end).day)
        first = dates_after(today, row["day"], 1)[0]
    elif data["kind"] == "interest":
        next_date = data.get("next_date")
        if not next_date or date.fromisoformat(next_date) <= today:
            raise ValueError("Podaj datę następnej spłaty (w przyszłości).")
        capital, interest = data.get("capital"), data.get("interest") or 0.0
        rate, count = data.get("rate"), data.get("count")
        if not capital or capital <= 0 or interest < 0 or rate is None or not 0 <= rate < 100:
            raise ValueError("Podaj pozostały kapitał i roczne oprocentowanie.")
        if not count or not 1 <= count <= 600:
            raise ValueError("Podaj liczbę pozostałych rat.")
        if data["installment"] <= capital * rate / 1200 and count > 1:
            raise ValueError("Rata nie pokrywa nawet odsetek. Sprawdź kwoty.")
        first = date.fromisoformat(next_date)
        row.update(capital=capital, interest=interest, rate=rate, rrso=data.get("rrso"), count=int(count),
                   next_date=next_date, day=first.day)
    else:
        raise ValueError("Wybierz rodzaj kredytu.")
    with db.conn() as c:
        if loan_id:
            c.execute(f"UPDATE loans SET {', '.join(f'{k}=?' for k in row)} WHERE id=?", [*row.values(), loan_id])
        else:
            row["since"] = first.replace(day=1).isoformat()
            c.execute(f"INSERT INTO loans ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))


def delete(loan_id):
    with db.conn() as c:
        c.execute("DELETE FROM loans WHERE id=?", [loan_id])
