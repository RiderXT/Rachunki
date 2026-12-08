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
        rows = [dict(r) for r in c.execute("SELECT * FROM loans ORDER BY id")]
        for loan in rows:
            loan["payments"] = [dict(p) for p in c.execute(
                "SELECT * FROM loan_payments WHERE loan_id=? ORDER BY date, id", [loan["id"]])]
    return rows


def get(loan_id):
    loan = next((x for x in load() if x["id"] == loan_id), None)
    if not loan:
        raise ValueError("Nie ma takiego kredytu.")
    return loan


def annuity(capital, rate, count):
    """Rata równa spłacająca kapitał w `count` miesięcy."""
    r = rate / 1200
    return capital / count if not r else capital * r / (1 - (1 + r) ** -count)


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
    return simulate(loan)


def simulate(loan, planned=()):
    """Kredyt z odsetkami: raty wg harmonogramu, zapisane wpłaty i (w kalkulatorze) planowane nadpłaty
    `planned` jako (data, kwota, skutek). Każda wpłata pokrywa najpierw odsetki, reszta zmniejsza kapitał."""
    as_of = date.fromisoformat(loan["as_of"])
    first = date.fromisoformat(loan["next_date"])
    days = dates_after(max(as_of, first - timedelta(days=1)), loan["day"], loan["count"])
    saved = [p for p in loan.get("payments", []) if p["counted"]]
    paid = {p["date"][:7]: p for p in saved if p["kind"] == "rata"}   # wpłacona rata zastępuje planową
    events = []
    for i, d in enumerate(days):
        real = paid.pop(d.isoformat()[:7], None)
        events.append((date.fromisoformat(real["date"]) if real else d, 1, "rata",
                       real["amount"] if real else None, None, i))
    events += [(date.fromisoformat(p["date"]), 0, "rata", p["amount"], None, None) for p in paid.values()]
    events += [(date.fromisoformat(p["date"]), 2, "extra", p["amount"], p["effect"], None)
               for p in saved if p["kind"] == "extra"]
    events += [(d, 2, "extra", amount, effect, None) for d, amount, effect in planned]

    capital, interest, last, installment, done = loan["capital"], loan["interest"], as_of, loan["installment"], 0
    out = []
    for d, _, kind, amount, effect, index in sorted(events, key=lambda e: e[:2]):
        interest += capital * loan["rate"] / 100 / 365 * max(0, (d - last).days)
        last = max(last, d)
        total = capital + interest
        if total < 0.005:
            break
        if amount is None:                                          # planowa rata; ostatnia domyka kredyt
            amount = total if index == len(days) - 1 else installment
        amount = min(amount, total)
        paid_interest = min(interest, amount)
        interest -= paid_interest
        capital = max(0.0, capital - (amount - paid_interest))
        out.append({"date": d, "kind": kind, "amount": amount, "interest": paid_interest,
                    "capital": amount - paid_interest, "after": capital, "unpaid": interest})
        if index is not None:
            done = index + 1
        if kind == "extra" and effect == "installment" and len(days) > done:
            installment = annuity(capital, loan["rate"], len(days) - done)
    return out


def state(loan, today=None):
    """Stan na dziś: ile do spłaty, następna rata, ile rat zostało i kiedy koniec."""
    today = today or date.today()
    plan = schedule(loan)
    future = [p for p in plan if p["date"] > today and p.get("kind", "rata") == "rata"]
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
        capital, interest, last = p["after"], p["unpaid"], p["date"]
    interest += capital * loan["rate"] / 100 / 365 * max(0, (today - last).days)
    out.update(capital=capital, interest=interest, balance=capital + interest,
               interest_left=sum(p["interest"] for p in plan if p["date"] > today))
    return out


def calculator(loan, lump=None, monthly=None, today=None):
    """Porównanie wariantów nadpłaty z dalszą spłatą bez nadpłat."""
    today = today or date.today()
    base = simulate(loan)
    future = [p for p in base if p["date"] > today and p["kind"] == "rata"]
    if not future:
        return None
    interest = lambda plan: sum(p["interest"] for p in plan if p["date"] > today)  # noqa: E731

    def result(planned):
        plan = simulate(loan, planned)
        rates = [p for p in plan if p["date"] > today and p["kind"] == "rata"]
        return {"saved": interest(base) - interest(plan), "end": plan[-1]["date"],
                "months": len(future) - len(rates), "installment": rates[0]["amount"] if rates else 0.0}

    out = {"base": {"installment": future[0]["amount"], "end": base[-1]["date"], "interest": interest(base),
                    "left": len(future)}, "lump": None, "monthly": None}
    if lump and lump > 0:
        out["lump"] = {k: result([(today, lump, k)]) for k in ("term", "installment")}
    extra = (monthly or 0) - future[0]["amount"]
    if extra > 0:
        days = [p["date"] for p in future]
        every = {n: result([(days[i], extra * n, "term") for i in range(n - 1, len(days), n)]) for n in (1, 3, 6, 12)}
        out["monthly"] = {"extra": extra, "every": every}
    return out


def add_payment(loan_id, when, amount, kind, effect, today=None):
    today = today or date.today()
    loan = get(loan_id)
    if loan["kind"] != "interest":
        raise ValueError("Wpłaty zapisuje się tylko przy kredycie z odsetkami.")
    if not amount or amount <= 0:
        raise ValueError("Podaj kwotę wpłaty.")
    if not when or date.fromisoformat(when) > today:
        raise ValueError("Podaj datę wpłaty (dzisiejszą albo wcześniejszą).")
    if when < loan["as_of"]:
        raise ValueError(f"Wpłata sprzed {date.fromisoformat(loan['as_of']):%d.%m.%Y} jest już w stanie kredytu z tego dnia.")
    if kind not in ("rata", "extra"):
        raise ValueError("Wybierz rodzaj wpłaty.")
    effect = (effect if effect in ("term", "installment") else "term") if kind == "extra" else None
    with db.conn() as c:
        c.execute("INSERT INTO loan_payments (loan_id, date, amount, kind, effect) VALUES (?,?,?,?,?)",
                  [loan_id, when, amount, kind, effect])


def delete_payment(payment_id):
    with db.conn() as c:
        c.execute("DELETE FROM loan_payments WHERE id=?", [payment_id])


def in_month(loan, month):
    """Rata przypadająca w miesiącu (data, kwota) albo None. Nie sięga przed dodanie kredytu."""
    d = pay_date(month, loan["day"])
    since = date.fromisoformat(loan["since"])
    if loan["kind"] == "fixed":        # stała rata jest na liście od miesiąca dodania, także gdy jej dzień już minął
        since = min(since, date.fromisoformat(loan["as_of"]).replace(day=1))
        if d > date.fromisoformat(loan["end_date"]):
            return None
    if d < since:
        return None
    if d <= date.fromisoformat(loan["as_of"]):                 # sprzed aktualizacji z banku: sama rata
        return d, loan["installment"]
    match = next((p for p in schedule(loan) if p.get("kind", "rata") == "rata"
                  and (p["date"].year, p["date"].month) == (d.year, d.month)), None)
    return (match["date"], match["amount"]) if match else None


def monthly_total(today=None):
    """Suma najbliższych rat wszystkich trwających kredytów."""
    return sum(s["next"]["amount"] for s in (state(x, today) for x in load()) if s["next"])


def upcoming(today=None, days=30):
    today = today or date.today()
    out = []
    for loan in load():
        for p in schedule(loan):
            if p.get("kind", "rata") == "rata" and today <= p["date"] <= today + timedelta(days=days):
                out.append({"date": p["date"], "name": loan["name"], "amount": p["amount"]})
    return out


def save(data, loan_id=None, today=None):
    """Zapis nowego albo edytowanego kredytu; wartości obowiązują na dziś."""
    today = today or date.today()
    if data["kind"] == "interest" and data.get("as_of"):
        if date.fromisoformat(data["as_of"]) > today:
            raise ValueError("Data stanu nie może być z przyszłości.")
        today = date.fromisoformat(data["as_of"])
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
        pay_day = int(data.get("day") or date.fromisoformat(end).day)
        if not 1 <= pay_day <= 31:
            raise ValueError("Dzień spłaty to liczba od 1 do 31.")
        end = pay_date(pd.Period(end, "M"), pay_day).isoformat()     # ostatnia rata w dniu spłaty
        row.update(end_date=end, remaining=data.get("remaining"), day=pay_day)
        first = dates_after(today, row["day"], 1)[0]
    elif data["kind"] == "interest":
        next_date = data.get("next_date")
        if not next_date or date.fromisoformat(next_date) <= today:
            raise ValueError("Data następnej spłaty musi być po dacie stanu.")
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
            old = c.execute("SELECT * FROM loans WHERE id=?", [loan_id]).fetchone()
            c.execute(f"UPDATE loans SET {', '.join(f'{k}=?' for k in row)} WHERE id=?", [*row.values(), loan_id])
            if old and row["kind"] == "fixed":
                c.execute("UPDATE loans SET since=? WHERE id=?",
                          [min(old["since"], old["as_of"][:8] + "01", today.replace(day=1).isoformat()), loan_id])
            if old and old["as_of"] != row["as_of"]:             # nowszy stan z banku zawiera starsze wpłaty
                c.execute("UPDATE loan_payments SET counted = (date >= ?) WHERE loan_id=?", [row["as_of"], loan_id])
        else:
            row["since"] = (today if row["kind"] == "fixed" else first).replace(day=1).isoformat()
            c.execute(f"INSERT INTO loans ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))


def delete(loan_id):
    with db.conn() as c:
        c.execute("DELETE FROM loan_payments WHERE loan_id=?", [loan_id])
        c.execute("DELETE FROM loans WHERE id=?", [loan_id])
