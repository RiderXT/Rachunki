"""Paliwo w Rachunkach. Źródła, w kolejności ważności:
1. aplikacja Tankowania (/share/tankowania/tankowania.json): bieżące dane, tylko z nich liczona jest średnia,
2. historia zaimportowana z Drivvo (tabela fuel_history): poglądowe wydatki z poprzednich lat,
3. dawne faktury za paliwo zapisane w Rachunkach: tylko tam, gdzie nie ma dwóch poprzednich źródeł."""
import csv
import io
import json
import os
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from app import db, stats

KINDS = {"LPG": "lpg", "Benzyna 95": "pb95", "Benzyna 98": "pb98", "Benzyna": "benzyna", "Diesel": "diesel"}


def export_path():
    return Path(os.environ.get("TANKOWANIA_PATH", "/share/tankowania/tankowania.json"))


def frame(rows):
    """Zakupy paliwa w tym samym układzie co faktury, żeby działały na nich zwykłe statystyki."""
    f = pd.DataFrame(rows, columns=["date", "amount", "liters"])
    day = pd.to_datetime(f["date"].astype("string").str[:10], errors="coerce")
    out = pd.DataFrame({"utility": "paliwo", "issue_date": day, "period_start": day, "period_end": day,
                        "amount_gross": pd.to_numeric(f["amount"]), "consumption": pd.to_numeric(f["liters"])})
    return out[out["issue_date"].notna() & out["amount_gross"].notna()]


def tankowania():
    """Tankowania ze wszystkich pojazdów; None, gdy pliku nie ma albo nie da się go odczytać."""
    try:
        entries = json.loads(export_path().read_text(encoding="utf-8"))["entries"]
        return frame([(e["date"], e["total"], e.get("liters")) for e in entries if e.get("kind") == "fuel"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def archive():
    with db.conn() as c:
        rows = c.execute("SELECT date, amount, liters FROM fuel_history").fetchall()
    return frame([tuple(r) for r in rows])


def combined(bills):
    """Faktury za media plus całe znane paliwo, bez podwójnego liczenia tych samych okresów."""
    current, old = tankowania(), archive()
    legacy = bills[bills["utility"] == "paliwo"]
    if current is not None and not current.empty:
        start = current["issue_date"].min()
        old = old[old["issue_date"] < start]
        legacy = legacy[legacy["issue_date"] < start]
    if not old.empty:
        legacy = legacy[~legacy["issue_date"].between(old["issue_date"].min(), old["issue_date"].max())]
    parts = [p for p in (bills[bills["utility"] != "paliwo"], current, old, legacy) if p is not None and not p.empty]
    return pd.concat(parts, ignore_index=True) if parts else bills


def average(today=None):
    """Miesięczny wydatek liczony tak jak „Prognoza miesięczna” w Tankowaniach: koszt od pierwszego do ostatniego
    tankowania / liczba dni x 30, osobno dla pojazdu. Pojazdy bez tankowania od 90 dni nie są doliczane."""
    today = today or date.today()
    try:
        entries = json.loads(export_path().read_text(encoding="utf-8"))["entries"]
        vehicles = {}
        for e in entries:
            if e.get("kind") == "fuel":
                vehicles.setdefault(e.get("vehicle"), []).append((date.fromisoformat(e["date"][:10]), e["total"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None
    total = None
    for fills in vehicles.values():
        first, last = min(d for d, _ in fills), max(d for d, _ in fills)
        days = (last - first).days + 1
        if days > 1 and (today - last).days <= 90:
            total = (total or 0.0) + sum(v for _, v in fills) / days * 30
    return total


def fills():
    """Surowe tankowania z aplikacji Tankowania, od najstarszego; [] gdy brak danych."""
    try:
        entries = json.loads(export_path().read_text(encoding="utf-8"))["entries"]
        return sorted((e for e in entries if e.get("kind") == "fuel"),
                      key=lambda e: (e["date"][:10], e.get("id") or 0))
    except (OSError, ValueError, KeyError, TypeError):
        return []


def extras():
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM fuel_extra ORDER BY date DESC, id DESC")]


def add_extra(amount, when, note="", today=None):
    today = today or date.today()
    if not amount or amount <= 0:
        raise ValueError("Podaj kwotę większą od zera.")
    if not when or when > today.isoformat():
        raise ValueError("Data nie może być z przyszłości.")
    with db.conn() as c:
        c.execute("INSERT INTO fuel_extra (date, amount, note) VALUES (?,?,?)", [when, amount, note[:80]])


def delete_extra(extra_id):
    with db.conn() as c:
        c.execute("DELETE FROM fuel_extra WHERE id=?", [extra_id])


def set_limit(value, today=None):
    """Pamięta limit od bieżącego miesiąca, żeby jego zmiana nie przeliczała reszt z poprzednich."""
    month = (today or date.today()).strftime("%Y-%m")
    history = db.get_setting("fuel_limits", {})
    db.set_setting("fuel_limits", {**history, month: value} if value else {})


def carry(budget, today):
    """Niewydane (albo przekroczone) z poprzednich miesięcy, od miesiąca ustawienia limitu."""
    history = db.get_setting("fuel_limits", {})
    if not history:
        set_limit(budget, today)
        return 0.0
    spent = {}
    for e in fills():
        spent[e["date"][:7]] = spent.get(e["date"][:7], 0.0) + e["total"]
    for e in extras():
        spent[e["date"][:7]] = spent.get(e["date"][:7], 0.0) + e["amount"]
    total, limit, current = 0.0, budget, pd.Period(today, "M")
    for month in pd.period_range(min(history), current - 1, freq="M") if pd.Period(min(history), "M") < current else []:
        limit = history.get(str(month), limit if month > pd.Period(min(history), "M") else history[min(history)])
        total += limit - spent.get(str(month), 0.0)
    return total


def month_status(budget, today=None):
    """Ile z miesięcznego limitu wydano i czy reszta starczy do końca miesiąca (tempo jak w prognozie Tankowań)."""
    today = today or date.today()
    now = [e for e in fills() if e["date"][:7] == today.strftime("%Y-%m")]
    own = sum(e["amount"] for e in extras() if e["date"][:7] == today.strftime("%Y-%m"))
    spent = sum(e["total"] for e in now) + own
    out = {"spent": spent, "count": len(now), "liters": sum(e.get("liters") or 0 for e in now),
           "left": None, "until": None, "enough": None, "missing": 0.0, "carry": 0.0, "available": None}
    if not budget:
        return out
    end = (today.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    daily = (average(today) or 0.0) / 30
    out["carry"] = carry(budget, today)
    out["available"] = budget + out["carry"]
    out["left"] = out["available"] - spent
    if out["left"] < 0:
        out.update(enough=False, until=today, missing=-out["left"] + daily * (end - today).days)
    elif daily:
        need = daily * (end - today).days
        out["enough"] = out["left"] >= need
        out["until"] = end if out["enough"] else today + timedelta(days=int(out["left"] / daily))
        out["missing"] = max(0.0, need - out["left"])
    return out


def status_text(s):
    if s["left"] is None:
        return f"w tym miesiącu {s['spent']:.0f} zł"
    moved = f" (w tym {s['carry']:+.0f} z poprzednich)" if abs(s["carry"]) >= 0.5 else ""
    text = f"w tym miesiącu wydane {s['spent']:.0f} z {s['available']:.0f} zł{moved}" + (
        f", do wydania {s['left']:.0f} zł" if s["left"] >= 0 else f", przekroczone o {-s['left']:.0f} zł")
    if s["enough"] is True:
        text += " · starczy do końca miesiąca"
    elif s["enough"] is False and s["left"] >= 0:
        text += f" · starczy do ok. {s['until']:%d.%m}"
    return text


def vehicles():
    """Najważniejsze liczby dla każdego auta."""
    groups = {}
    for e in fills():
        groups.setdefault(e.get("vehicle") or "Auto", []).append(e)
    out = []
    for name, items in groups.items():
        last = items[-1]
        consumption = {}
        for kind in sorted({e.get("fuel") or "" for e in items}):      # od pełnego do pełnego, jak w Tankowaniach
            start, liters, km, used = None, 0.0, 0, 0.0
            for e in (x for x in items if (x.get("fuel") or "") == kind):
                if e.get("missed"):
                    start = None
                if start is not None:
                    liters += e.get("liters") or 0
                if e.get("full") and e.get("odometer"):
                    if start is not None and e["odometer"] > start["odometer"]:
                        km, used = km + e["odometer"] - start["odometer"], used + liters
                    start, liters = e, 0.0
            if km:
                consumption[kind] = used / km * 100
        days = [date.fromisoformat(e["date"][:10]) for e in items]
        gap = (days[-1] - days[0]).days / (len(days) - 1) if len(days) > 1 else None
        out.append({"name": name, "last": last, "consumption": consumption, "gap": gap,
                    "next": days[-1] + timedelta(days=round(gap)) if gap else None,
                    "price": last["total"] / last["liters"] if last.get("liters") else None})
    return out


def by_year(bills):
    f = bills[(bills["utility"] == "paliwo") & bills["amount_gross"].notna() & bills["issue_date"].notna()]
    if f.empty:
        return []
    out = []
    for year, g in f.groupby(f["issue_date"].dt.year):
        months = g["issue_date"].dt.month.nunique()
        out.append({"year": int(year), "cost": float(g["amount_gross"].sum()), "liters": float(g["consumption"].sum()),
                    "months": int(months), "avg": float(g["amount_gross"].sum()) / months})
    return out[::-1]


def usage_years(bills):
    """Litry na miesiąc i średnia cena litra w kolejnych latach; liczone z zakupów z zapisanymi litrami."""
    f = bills[(bills["utility"] == "paliwo") & bills["amount_gross"].notna() & bills["issue_date"].notna()
              & (bills["consumption"] > 0)]
    out = []
    for year, g in f.groupby(f["issue_date"].dt.year):
        months = int(g["issue_date"].dt.month.nunique())
        liters, cost = float(g["consumption"].sum()), float(g["amount_gross"].sum())
        out.append({"year": int(year), "months": months, "usage": liters / months, "cost": cost / months,
                    "price": cost / liters})
    return out


def parse_drivvo(data):
    """(pojazd, zakupy) z eksportu CSV Drivvo: tankowania oraz wydatki nazwane jak benzyna."""
    section, vehicle, header, out = "", "", True, []
    for row in csv.reader(io.StringIO(data.decode("utf-8-sig"))):
        if not row:
            continue
        if row[0].startswith("##"):
            section, header = row[0][2:], True
            continue
        if header:
            header = False
            continue
        try:
            if section == "Vehicle":
                vehicle = row[0]
            elif section == "Refuelling":
                for i in (2, 7, 12):                       # Drivvo pozwala na trzy paliwa w jednym wpisie
                    if len(row) > i + 3 and row[i] and float(row[i + 2]) > 0:
                        out.append((row[1], KINDS.get(row[i], row[i]), float(row[i + 3]) or None, float(row[i + 2])))
            elif section == "Expense" and "benzyn" in row[3].lower() and float(row[2]) > 0:
                out.append((row[1], "benzyna", None, float(row[2])))
        except (ValueError, IndexError):
            raise ValueError("To nie wygląda na eksport CSV z Drivvo.")
    for when, *_ in out:
        date.fromisoformat(when[:10])
    if not out:
        raise ValueError("W pliku nie ma tankowań. Czy to eksport CSV z Drivvo?")
    return vehicle, out


def import_drivvo(data):
    vehicle, rows = parse_drivvo(data)
    with db.conn() as c:
        before = c.execute("SELECT COUNT(*) FROM fuel_history").fetchone()[0]
        c.executemany("INSERT OR IGNORE INTO fuel_history (vehicle, date, kind, liters, amount) VALUES (?,?,?,?,?)",
                      [(vehicle, *r) for r in rows])
        added = c.execute("SELECT COUNT(*) FROM fuel_history").fetchone()[0] - before
    return added, len(rows) - added


def history_summary():
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT vehicle, COUNT(*) AS n, MIN(substr(date,1,10)) AS first, "
                                           "MAX(substr(date,1,10)) AS last, SUM(amount) AS amount "
                                           "FROM fuel_history GROUP BY vehicle ORDER BY first")]


def delete_history():
    with db.conn() as c:
        c.execute("DELETE FROM fuel_history")
