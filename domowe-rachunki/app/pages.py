"""Ekrany Faktury, Statystyki i Więcej nowego interfejsu: dane dla przeglądarki i zapisy.
Statystyki są opisane jako lista klocków (kafle, wykres, tabela, uwaga), które strona tylko rysuje."""
import io
import os
import re
from datetime import date
from pathlib import Path

import pandas as pd

from app import accounts, budget, checklist, db, fuel, heat, invoices, loans, meter, piggy, stats, subscriptions

MONTHS = "sty lut mar kwi maj cze lip sie wrz paź lis gru".split()
COLORS = {"prad": "#2a78d6", "gaz": "#eb6834", "woda": "#1baf7a", "paliwo": "#d99413"}
PALETTE = ["#4f7cff", "#eb6834", "#1baf7a", "#d99413", "#8b6fe8", "#c2568f", "#6b7688"]
EDIT_COLS = ["provider", "utility", "invoice_no", "issue_date", "period_start", "period_end", "amount_gross",
             "consumption", "unit", "note"]


# ---------- pomocnicze ----------
def money(v, dec=0):
    if v is None or pd.isna(v):
        return "–"
    return f"{v:,.{dec}f}".replace(",", " ").replace(".", ",") + " zł"


def num(v, dec=0, unit=""):
    if v is None or pd.isna(v):
        return "–"
    return (f"{v:,.{dec}f}".replace(",", " ").replace(".", ",") + f" {unit}").strip()


def iso(v):
    return None if v is None or pd.isna(v) else pd.Timestamp(v).date().isoformat()


def text(v):
    return v if isinstance(v, str) else ""


def number(v, label, required=False):
    s = str(v or "").replace(",", ".").replace(" ", "")
    if not s:
        if required:
            raise ValueError(f"{label}: podaj liczbę.")
        return None
    try:
        x = float(s)
    except ValueError:
        raise ValueError(f"{label}: to nie jest liczba.")
    if not -10_000_000 < x < 10_000_000:
        raise ValueError(f"{label}: wartość poza zakresem.")
    return x


def day(v, label, required=False):
    if not v:
        if required:
            raise ValueError(f"{label}: podaj datę.")
        return None
    try:
        return date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise ValueError(f"{label}: zła data.")


def load():
    with db.conn() as c:
        bills = stats.load_bills(c)
    sav = stats.suggested_savings(bills) if not bills.empty else None
    return bills, sav


def media_month(sav):
    return float(sav[sav["utility"] != "paliwo"]["per_month"].sum()) if sav is not None else 0.0


def safe_pdf(path):
    """Ścieżka do PDF-a tylko wtedy, gdy plik leży w PDF_DIR i istnieje."""
    if not text(path):
        return None
    p = Path(path).resolve()
    try:
        p.relative_to(Path(os.environ.get("PDF_DIR", "/pdf")).resolve())
    except ValueError:
        return None
    return p if p.is_file() else None


# ---------- klocki ----------
def tiles(*items):
    return {"t": "tiles", "items": [{"label": i[0], "value": i[1], "sub": i[2] if len(i) > 2 else ""} for i in items]}


def table(title, cols, rows, note=""):
    return {"t": "table", "title": title, "cols": cols, "rows": rows, "note": note}


def note(msg, kind=""):
    return {"t": "note", "text": msg, "kind": kind}


def xlabel(x):
    if isinstance(x, (pd.Timestamp, pd.Period)):
        return f"{MONTHS[x.month - 1]} {x.year % 100:02d}"
    if isinstance(x, int) and 1 <= x <= 12:
        return MONTHS[x - 1]
    return str(x)


def chart(kind, title, frame, names=None, colors=None, dec=0, note_=""):
    """Wykres z ramki: indeks = oś X, kolumny = serie."""
    names, colors = names or {}, colors or {}
    series = [{"name": str(names.get(c, c)), "color": colors.get(c, PALETTE[i % len(PALETTE)]),
               "values": [None if pd.isna(v) else round(float(v), 4) for v in frame[c]]}
              for i, c in enumerate(frame.columns)]
    return {"t": kind, "title": title, "x": [xlabel(i) for i in frame.index], "series": series, "dec": dec, "note": note_}


# ---------- statystyki ----------
def stats_general(bills, sav):
    out = []
    media = media_month(sav)
    everything = fuel.combined(bills)
    out.append(tiles(("Media miesięcznie", money(media), "prąd, gaz, woda"),
                     ("Paliwo miesięcznie", money(fuel.average()), "z Tankowań"),
                     ("Media w policzonych miesiącach", money(float(sav[sav["utility"] != "paliwo"]["last_sum"].sum()))),
                     ("Liczba faktur", str(len(bills)))))
    out += summary_change(bills, everything)
    monthly = stats.monthly_costs(everything)
    if not monthly.empty:
        out.append(chart("bars", "Koszty miesięczne", monthly.tail(12), stats.UTILITIES, COLORS))
    yearly = stats.yearly_costs(everything)
    if not yearly.empty:
        out.append(table("Koszty roczne", ["Rok"] + [stats.UTILITIES[u] for u in yearly.columns],
                         [[str(y)] + [num(v) for v in r] for y, r in zip(yearly.index, yearly.values)],
                         "Wg kalendarza, bieżący rok niepełny."))
    return out


def change(now, old):
    return "–" if not old else f"{(now / old - 1) * 100:+.0f}%"


def utility_daily(bills, utility):
    """(dobowe koszty i zużycie, pozycje do podziału opłat, rodzaje stałe, rodzaje zmienne, jednostka)."""
    with db.conn() as c:
        if utility == "woda":
            daily = stats.water_daily(c, bills)
            return daily, daily, ("abonament",), tuple(k for k in daily["kind"].unique()
                                                        if k not in ("abonament", "razem")), "m³"
        items = stats.item_daily(c, bills, utility)
    daily = stats.usage_daily(bills[bills["utility"] == utility], utility)
    return daily, items, stats.FIXED_KINDS[utility], stats.VARIABLE_KINDS[utility], "kWh"


def change_blocks(bills, utility, months, done):
    """Skąd zmiana kosztu oraz zużycie i cena w kolejnych latach."""
    daily, items, fixed, variable, unit = utility_daily(bills, utility)
    out = []
    y = stats.year_change(daily, items, months, done, fixed, variable)
    if y:
        diff = y["cost"] - y["cost_prev"]
        signed = lambda v: f"{v:+.0f} zł"  # noqa: E731
        rows = [[f"Zużycie {change(y['usage'], y['usage_prev'])}", signed(y["by_usage"])],
                [f"Cena za {unit} {change(y['price'], y['price_prev'])}", signed(y["by_price"])]]
        if y["split"]:
            rows.append(["Opłaty stałe", signed(y["by_fixed"])])
        if abs(y["by_other"]) >= 1:
            rows.append(["Pozostałe", signed(y["by_other"])])
        rows.append(["Razem", signed(diff)])
        info = (f"Cena za {unit}: {num(y['price_prev'], 2)} → {num(y['price'], 2)} zł"
                + (" (bez opłat stałych)." if y["split"] else " (razem z opłatami stałymi, brak pozycji z faktur)."))
        out.append(table(f"Skąd zmiana kosztu ({y['months']} mies. vs rok wcześniej)", ["Przyczyna", "Wpływ"], rows, info))
    years = stats.usage_years(daily, items, done, fixed, variable)
    if len(years) > 1:
        dec = 1 if unit == "m³" else 0
        split = all(r["price"] for r in years)
        out.append(table("Zużycie i cena wg lat", ["Rok", f"{unit}/mies.", "zł/mies.", f"zł/{unit}"],
                         [[f"{r['year']} ({r['months']})", num(r["usage"], dec), num(r["cost"]),
                           num(r["price"] if split else r["all_in"], 2)] for r in years],
                         "W nawiasie liczba pełnych miesięcy; niepełny rok może mieć inny sezon. "
                         + (f"zł/{unit} bez opłat stałych." if split else f"zł/{unit} z opłatami stałymi.")))
    return out


def summary_change(bills, everything):
    """Jedna tabela: o ile zmieniło się zużycie, cena i koszt każdego medium."""
    rows = []
    for u in ("prad", "gaz", "woda"):
        ub = bills[bills["utility"] == u]
        done = stats.complete_months(ub) if not ub.empty else []
        if not done:
            continue
        daily, items, fixed, variable, _ = utility_daily(bills, u)
        y = stats.year_change(daily, items, done[-12:], done, fixed, variable)
        if y:
            rows.append([f"{stats.UTILITIES[u]} ({y['months']})", change(y["usage"], y["usage_prev"]),
                         change(y["price"], y["price_prev"]), change(y["cost"], y["cost_prev"])])
    years = fuel.usage_years(everything)
    if len(years) > 1:
        old, now = years[-2], years[-1]
        rows.append([f"Paliwo ({now['year']}/{old['year']})", change(now["usage"], old["usage"]),
                     change(now["price"], old["price"]), change(now["cost"], old["cost"])])
    if not rows:
        return []
    return [table("Rok do roku: co się zmieniło", ["", "Zużycie", "Cena", "Koszt"], rows,
                  "Media: te same miesiące rok wcześniej (w nawiasie ile). Paliwo: średnie miesięczne w dwóch "
                  "ostatnich latach z danymi.")]


def usage_blocks(daily, done, months, unit, price, price_title):
    totals, compare, n_common = stats.compare_table(daily, months, done)
    name = lambda k: stats.METERS.get(k, "Razem" if k == "razem" else k)  # noqa: E731
    dec = 1 if unit == "m³" else 0
    out = []
    if "razem" in totals.index:
        out.append(tiles(("Zużycie", num(totals.loc["razem", "usage"], dec, unit)),
                         ("Koszt", money(totals.loc["razem", "cost"])),
                         ("Średnio miesięcznie", money(totals.loc["razem", "cost"] / len(months))),
                         (f"Koszt za {unit}", money(totals.loc["razem", "price"], 2), "z opłatami stałymi")))
        if len(totals) > 2:
            out.append(table("Wg licznika", ["", unit, "Koszt", f"zł/{unit}"],
                             [[name(k), num(r.usage, dec), money(r.cost), num(r.price, 2)]
                              for k, r in totals.iterrows()]))
    if compare.empty:
        out.append(note("Rok do roku: porównanie pojawi się, gdy będą dane z tych samych miesięcy rok wcześniej."))
    else:
        pct = lambda v: "–" if pd.isna(v) else f"{v:+.0f}%"  # noqa: E731
        out.append(table(f"Rok do roku ({n_common} mies.)", ["", "Teraz", "Rok wcześniej", "Zmiana"],
                         [row for k, r in compare.iterrows() for row in (
                             [f"{name(k)}: {unit}", num(r.usage, dec), num(r.usage_prev, dec), pct(r.usage_chg)],
                             [f"{name(k)}: zł", money(r.cost), money(r.cost_prev), pct(r.cost_chg)])]))
    for value, title, d in (("usage", f"Zużycie miesięczne ({unit})", dec), ("cost", "Koszt miesięczny (zł)", 0)):
        monthly = stats.monthly_by_meter(daily, months, value)
        if not monthly.empty:
            out.append(chart("bars", title, monthly, {c: name(c) for c in monthly.columns}, COLORS, d))
    overlay = stats.year_overlay(daily, done, "cost")
    if overlay.shape[1] > 1:
        out.append(chart("lines", "Koszt: porównanie lat", overlay))
    if len(price) > 1:
        out.append(chart("lines", price_title, price, {c: name(c) for c in price.columns}, COLORS, 2))
    return out


def meter_blocks(e):
    """Kafle z szacunkiem prądu z licznika w domu."""
    if e.get("error"):
        return [note(e["error"])]
    out = []
    since, month = e.get("since"), e.get("month")
    items = []
    if since:
        items += [("Od ostatniej faktury", num(since["kwh"], 0, "kWh"), f"od {since['date']}"),
                  ("Koszt od faktury", money(since["cost"]), "szacunek")]
    if month:
        items += [("Ten miesiąc", num(month["used"], 0, "kWh"), "dotąd"),
                  ("Prognoza miesiąca", money(month["cost"]), num(month["kwh"], 0, "kWh"))]
    if items:
        out.append(tiles(*items))
    if e["price"] is None:
        out.append(note("Kwot nie da się policzyć: żadna faktura Enei nie ma zużycia w kWh. Wgraj fakturę z PDF."))
    out.append(note(f"Z licznika w domu, korekta ×{num(e['factor'], 3)}." if e["calibrated"] else
                    "Z licznika w domu, jeszcze bez kalibracji. Dodaj odczyty w Więcej → Licznik prądu."))
    return out


def fund_page():
    f = accounts.fund()
    tbl = subscriptions.periodic_table(subscriptions.load("periodic"))
    summ = subscriptions.periodic_summary(tbl)
    history = accounts.deposits(accounts.FUND)
    rows = [[f"Stan wpisany {f['since']}" if f["since"] else "Stan początkowy", money(f["start"], 2)],
            ["Późniejsze wpłaty", money(f["paid"], 2)]]
    if f["spent"]:
        rows.append(["Zapłacone koszty", money(-f["spent"], 2)])
    blocks = [table("Skąd ta kwota", ["", "zł"], rows + [["Odłożone teraz", money(f["balance"], 2)]])]
    if not tbl.empty:
        blocks.append(table("Najbliższe koszty", ["Koszt", "Termin", "Kwota"],
                            [[r.name, iso(r.next_due) or "–", money(r.amount)] for r in tbl.head(6).itertuples()]))
    return {"utility": accounts.FUND, "name": "Koszty roczne", "fund": {**f, "target": summ["target_now"],
            "monthly": summ["monthly"]}, "state": None, "blocks": blocks, "deposits": history[:24],
            "today": date.today().isoformat(), "last_amount": history[0]["amount"] if history else None,
            "rule": accounts.rule(accounts.FUND) or {"amount": None, "day": 11, "from": date.today().isoformat()}}


def fund_set(body):
    amount = number(body.get("amount"), "Odłożono")
    if amount is None or amount < 0:
        raise ValueError("Podaj, ile jest odłożone (0 lub więcej).")
    accounts.set_fund(amount)
    return "Zapisano stan."


def breakdown_page(which):
    """Z czego składa się kwota z kafelka na Starcie."""
    _, sav = load()
    groups = []
    media = []
    for u in ("prad", "gaz", "woda"):
        r = sav[sav["utility"] == u] if sav is not None else None
        if r is not None and not r.empty and r.iloc[0]["per_month"] > 0:
            media.append({"type": u, "name": stats.UTILITIES[u], "amount": float(r.iloc[0]["per_month"]),
                          "info": f"średnia z {int(r.iloc[0]['months_used'])} mies."})
    groups.append(("Media", media))
    if which == "fixed":
        everything = subscriptions.load()
        for title, category, kind in (("Subskrypcje", "sub", "sub"), ("Koszty roczne", "periodic", "per")):
            rows = everything[(everything["category"] == category) & everything["active"]]
            groups.append((title, [{"type": kind, "name": r.name,
                                    "amount": float(subscriptions.monthly_equiv(r.amount, r.cycle)),
                                    "info": f"{money(r.amount, 2)} · {subscriptions.CYCLES[r.cycle]}"}
                                   for r in rows.itertuples()]))
        credit = []
        for loan in loans.load():
            nxt = loans.state(loan)["next"]
            if nxt:
                credit.append({"type": "loan", "name": loan["name"], "amount": float(nxt["amount"]),
                               "info": f"rata {nxt['date']:%d.%m}"})
        groups.append(("Kredyty", credit))
        if piggy.amount():
            groups.append(("Skarbonka", [{"type": "save", "name": "Skarbonka", "amount": piggy.amount(),
                                          "info": f"odkładane {piggy.get()['day']}. dnia miesiąca"}]))
        fuel_avg = budget.fuel_monthly()
        if fuel_avg:
            groups.append(("Paliwo", [{"type": "paliwo", "name": "Paliwo", "amount": float(fuel_avg),
                                       "info": "zadeklarowana kwota" if budget.declared("paliwo")
                                       else "średnio miesięcznie z Tankowań"}]))
    out = [{"title": t, "total": sum(i["amount"] for i in items), "items": items} for t, items in groups if items]
    return {"name": "Odkładaj na media" if which == "media" else "Stałe wydatki",
            "total": sum(g["total"] for g in out), "groups": out}


def account_page(utility):
    if utility == accounts.FUND:
        return fund_page()
    if utility not in accounts.NAMES:
        raise ValueError("Nie ma takiego konta.")
    bills, _ = load()
    state = accounts.state(bills, utility) if not bills.empty else None
    history = accounts.deposits(utility)
    rule = accounts.rule(utility)
    blocks = []
    if state:
        value = state["balance"]
        rows = [[f"Z faktury z {state['invoice_date']}", money(state["invoice_balance"], 2)],
                ["Wpłaty po tej fakturze", money(state["paid"], 2)]]
        if state["charged"]:
            rows.append(["Późniejsze faktury", money(-state["charged"], 2)])
        blocks.append(table("Skąd ta kwota", ["", "zł"], rows + [["Stan teraz", money(value, 2)]]))
        if utility == "prad":
            e = meter.estimate(bills)
            blocks += meter_blocks(e)
            since = e.get("since")
            if since and since["cost"] is not None:
                left = value - since["cost"]
                blocks.append(tiles(("Po zużyciu od faktury", money(abs(left)),
                                     "zostanie nadpłaty" if left >= 0 else "trzeba będzie dopłacić")))
    else:
        blocks.append(note("Żadna faktura nie ma jeszcze salda. Pojawi się po wgraniu faktury rozliczeniowej z PDF."))
    since = (date.fromisoformat(state["invoice_date"]) + pd.Timedelta(days=1)).isoformat() if state else None
    return {"utility": utility, "name": accounts.NAMES[utility], "state": state, "blocks": blocks,
            "deposits": history[:24], "today": date.today().isoformat(),
            "last_amount": history[0]["amount"] if history else None,
            "rule": rule or {"amount": None, "day": 10, "from": since or date.today().isoformat()}}


def deposit_add(body):
    accounts.add(body.get("utility"), day(body.get("date"), "Data", True), number(body.get("amount"), "Kwota", True))
    return "Dodano wpłatę."


def deposit_delete(body):
    accounts.delete(int(body["id"]))
    return "Usunięto wpłatę."


def deposit_rule(body):
    accounts.set_rule(body.get("utility"), number(body.get("amount"), "Kwota"),
                      int(number(body.get("day"), "Dzień") or 0), day(body.get("from"), "Od dnia"))
    return "Zapisano wpłatę comiesięczną."


def meter_page():
    bills, _ = load()
    data, error = meter.series()
    blocks = []
    if error:
        blocks.append(note(error))
    else:
        e = meter.estimate(bills)
        blocks += meter_blocks(e)
        blocks.append(note(f"Dane sensora w Home Assistant: {e['first']} – {e['last']}."))
        if e["samples"]:
            blocks.append(table("Porównania", ["Okres", "Enea kWh", "Dom kWh", "Korekta"],
                                [[s["label"], num(s["official"]), num(s["sensor"]),
                                  num(s["ratio"], 3) + ("" if s["used"] else " (pominięte)")] for s in e["samples"]]))
        else:
            blocks.append(note("Nie ma jeszcze okresu do porównania: potrzebna faktura, której cały okres obejmują dane "
                               "sensora, albo dwa odczyty licznika zewnętrznego."))
    return {"blocks": blocks, "readings": meter.readings()[::-1], "sensor": meter.sensor(),
            "today": date.today().isoformat()}


def heat_page():
    bills, _ = load()
    blocks = []
    e = heat.estimate(bills)
    if e.get("error"):
        return {"blocks": [note(e["error"])]}
    cal, month, today = e["cal"], e["month"], e["today"]
    items = [("Gaz dziś", money(today["cost"]), num(today["kwh"], 0, "kWh")),
             ("Ten miesiąc", money(month["cost"]), num(month["kwh"], 0, "kWh") + " dotąd"),
             ("Prognoza miesiąca", money(month["forecast_cost"]), num(month["forecast_kwh"], 0, "kWh"))]
    if e.get("since"):
        items.append(("Od ostatniej faktury", money(e["since"]["cost"]), num(e["since"]["kwh"], 0, "kWh") + f" od {e['since']['date']}"))
    blocks.append(tiles(*items))
    rows = sorted(((heat.ROOMS[r], month["rooms"][r], month["room_cost"][r], cal["rooms"][r]) for r in heat.ROOMS),
                  key=lambda x: -x[1])
    blocks.append(table("Pokoje w tym miesiącu", ["Pokój", "kWh", "Koszt", "kWh na godzinę grzania"],
                        [[n, num(k), money(c), num(w, 2)] for n, k, c, w in rows],
                        "Koszt = kWh x cena zmienna z ostatniej faktury; opłaty stałe są osobno."))
    price = "brak cen z faktur" if e["price"] is None else f"{num(e['price'], 4)} zł/kWh zmienne, {money(e['fixed'])} opłat stałych miesięcznie"
    blocks.append(note(f"Ceny z ostatniej faktury: {price}."))
    err = "" if cal["error"] is None else f" Średni błąd względem faktur: {cal['error'] * 100:.1f}%."
    kind = "z osobnymi współczynnikami pokoi" if cal["detailed"] else "ze wspólnym współczynnikiem (za mało faktur na podział pokoi)"
    blocks.append(note(f"Model dopasowany do {cal['count']} faktur, {kind}. Baza (ciepła woda, kuchnia): "
                       f"{num(cal['base_day'], 1)} kWh na dobę.{err}"
                       + (f" Poprawka na mróz: +{num(cal['cold'], 3)} kWh na godzinę grzania za każdy stopień poniżej {heat.COLD_LIMIT:.0f}°C "
                          f"(temperatura z {heat.temp_sensor()}; dni bez jej historii uzupełnione średnią miesiąca)." if cal["with_cold"] else ""), "good" if cal["error"] is not None and cal["error"] < 0.1 else ""))
    blocks.append(table("Faktury i model", ["Okres", "Faktura kWh", "Model kWh", "Różnica", "Kwota"],
                        [[s["label"], num(s["invoice"]), num(s["model"]),
                          (f"{(s['model'] / s['invoice'] - 1) * 100:+.0f}%" if s["used"] else "brak danych HA"),
                          money(s["amount"]) if s["amount"] is not None else ""]
                         for s in reversed(cal["samples"])]))
    return {"blocks": blocks}


def reading_add(body):
    meter.add_reading(day(body.get("date"), "Data", True), number(body.get("kwh"), "Stan licznika", True))
    return "Dodano odczyt."


def reading_delete(body):
    meter.delete_reading(int(body["id"]))
    return "Usunięto odczyt."


def meter_sensor(body):
    entity = str(body.get("sensor") or "").strip()
    if not re.fullmatch(r"sensor\.[a-z0-9_]+", entity):
        raise ValueError("Podaj nazwę encji, np. sensor.licznik_energy.")
    db.set_setting("power_sensor", entity)
    return "Zapisano sensor."


def stats_utility(bills, sav, utility, period):
    """Prąd, gaz albo woda: konto u dostawcy, zużycie i koszty, struktura rachunku, ceny i prognoza."""
    out = []
    ub = bills[bills["utility"] == utility]
    done = stats.complete_months(ub) if not ub.empty else []
    if utility != "woda":
        hist = stats.balance_history(bills, utility)
        if not hist.empty:
            state = accounts.state(bills, utility)
            monthly = float(sav.loc[sav["utility"] == utility, "per_month"].iloc[0])
            value = state["balance"]
            cover = num(value / monthly, 1, "mies.") if value > 0 and monthly > 0 else "–"
            out.append(tiles(("Nadpłata" if value >= 0 else "Zaległość", money(abs(value), 2), "z wpłatami"),
                             ("Wystarczy na", cover)))
            if utility == "prad":
                out += meter_blocks(meter.estimate(bills))
            if len(hist) > 1:
                out.append(chart("lines", "Stan konta u dostawcy", hist.set_index("date")[["balance"]],
                                 {"balance": "zł"}))
        with db.conn() as c:
            cov = stats.items_coverage(c, bills, utility)
        if not cov.empty and (~cov["ok"]).any():
            bad = cov[~cov["ok"]]
            out.append(table(f"Faktury z niepełnymi pozycjami: {len(bad)} z {len(cov)}",
                             ["Numer", "Kwota", "Różnica"],
                             [[text(r.invoice_no), money(r.amount_gross, 2), money(r.diff, 2)] for r in bad.itertuples()],
                             "Spróbuj przeliczyć faktury w Więcej → Import i przeliczanie."))
    if not done:
        out.append(note("Brak w pełni pokrytych miesięcy z fakturami. Dodaj faktury w zakładce Faktury."))
        return {"blocks": out}
    years = sorted({m.year for m in done}, reverse=True)
    choice = period if period.isdigit() and int(period) in years else "12"
    months = done[-12:] if choice == "12" else [m for m in done if m.year == int(choice)]
    periods = [["12", "Ostatnie 12 miesięcy"]] + [[str(y), f"Rok {y}"] for y in years]
    span = f"Pełne miesiące: {len(months)} ({months[0]} – {months[-1]})."
    if utility == "woda":
        with db.conn() as c:
            daily, price = stats.water_daily(c, bills), stats.water_price_series(c, bills)
        out += [note(span)] + change_blocks(bills, utility, months, done) \
            + usage_blocks(daily, done, months, "m³", price, "Cena za m³ (bez opłat stałych)")
        return {"blocks": out, "periods": periods, "period": choice}
    daily = stats.usage_daily(ub, utility)
    out += [note(span)] + change_blocks(bills, utility, months, done) + usage_blocks(daily, done, months, "kWh", stats.unit_price_series(ub, utility),
                                       "Koszt za kWh (z opłatami stałymi)")
    labels = stats.LABELS[utility]
    with db.conn() as c:
        items_daily = stats.item_daily(c, bills, utility)
        var, fixed_prices = stats.price_series(c, bills, utility)
        last12 = daily[daily["date"].dt.to_period("M").isin(done[-12:])]
        annual = float(last12["usage"].sum())
        actual = float(last12["cost"].sum())
        fc = stats.forecast(c, bills, utility, annual)
    struct = stats.cost_by_kind(items_daily, months)
    if not struct.empty and (struct.index != "razem").any():
        fixed = float(struct.loc[struct.index.isin(stats.FIXED_KINDS[utility]), "cost"].sum())
        variable = float(struct.loc[struct.index.isin(stats.VARIABLE_KINDS[utility]), "cost"].sum())
        out.append(table("Z czego składa się rachunek", ["Opłata", "Koszt", "Udział"],
                         [[labels.get(k, k), money(r.cost), f"{r.share:.0f}%"] for k, r in struct.iterrows()],
                         "Dystrybucja (razem) nie jest liczona do żadnej z sum poniżej."
                         if "dystrybucja" in struct.index else ""))
        out.append(tiles(("Opłaty stałe", money(fixed)), ("Zależne od zużycia", money(variable))))
    for title, frame, dec, unit in (("Ceny za kWh brutto", var, 4, "zł/kWh"),
                                    ("Opłaty stałe za miesiąc brutto", fixed_prices, 2, "zł/mies.")):
        if frame.empty:
            continue
        if len(frame) > 1:
            out.append(chart("lines", title, frame, dec=2))
        out.append(table(title if len(frame) == 1 else "Aktualnie", ["Opłata", unit],
                         [[k, num(v, dec)] for k, v in frame.ffill().iloc[-1].items()]))
    if fc:
        out.append(tiles(("Prognoza roczna", money(fc["annual_cost"]), f"{fc['annual_cost'] - actual:+.0f} zł vs 12 mies."),
                         ("Czyli miesięcznie", money(fc["per_month"])),
                         ("Stałe / miesiąc", money(fc["fixed_month"], 2)),
                         ("Cena za kWh", money(fc["per_kwh"], 3))))
        out.append(note(f"Prognoza przy obecnych cenach i zużyciu {num(annual)} kWh rocznie."))
    return {"blocks": out, "periods": periods, "period": choice}


def stats_fuel(bills):
    """Poglądowo: ile idzie na paliwo teraz i szło w poprzednich latach. Szczegóły są w Tankowaniach."""
    everything = fuel.combined(bills)
    years = fuel.by_year(everything)
    out = []
    if fuel.tankowania() is None:
        out.append(note("Nie widzę danych z aplikacji Tankowania. Uruchom ją albo zaktualizuj, a potem wróć tutaj."))
    if not years:
        out.append(note("Brak danych o paliwie. Historię z Drivvo zaimportujesz w Więcej → Import."))
        return {"blocks": out}
    this_year = next((y["cost"] for y in years if y["year"] == date.today().year), 0.0)
    out.append(tiles(("Średnio miesięcznie", money(fuel.average()), "z Tankowań"),
                     (f"W {date.today().year} roku", money(this_year))))
    out.append(table("Wydatki na paliwo wg lat", ["Rok", "Koszt", "Litry", "Na miesiąc"],
                     [[f"{y['year']} ({y['months']} mies.)", money(y["cost"]), num(y["liters"]), money(y["avg"])]
                      for y in years], "Liczone z miesięcy, w których były zakupy. Litry tylko tam, gdzie je zapisano."))
    used = fuel.usage_years(everything)
    if used:
        out.append(table("Zużycie i cena paliwa wg lat", ["Rok", "l/mies.", "zł/mies.", "zł/l"],
                         [[f"{r['year']} ({r['months']})", num(r["usage"]), num(r["cost"]), num(r["price"], 2)]
                          for r in used],
                         "Wszystkie paliwa i auta razem, więc cena litra zależy też od udziału LPG i benzyny."))
    chronological = pd.DataFrame({"cost": [y["cost"] for y in years[::-1]]}, index=[str(y["year"]) for y in years[::-1]])
    out.append(chart("bars", "Rok do roku", chronological, {"cost": "Paliwo"}, {"cost": COLORS["paliwo"]}))
    monthly = stats.monthly_costs(everything[everything["utility"] == "paliwo"])
    out.append(chart("bars", "Ostatnie miesiące z zakupami", monthly[["paliwo"]].tail(12), {"paliwo": "Paliwo"},
                     {"paliwo": COLORS["paliwo"]}))
    return {"blocks": out}


def stats_page(tab, period):
    bills, sav = load()
    if tab == "fuel":
        return stats_fuel(bills)
    if bills.empty:
        return {"blocks": [note("Brak danych. Dodaj pierwszą fakturę albo zaimportuj CSV.")]}
    if tab in ("prad", "gaz", "woda"):
        return stats_utility(bills, sav, tab, period)
    return {"blocks": stats_general(bills, sav)}


# ---------- faktury ----------
def bills_page():
    bills, _ = load()
    rows = bills.sort_values(["issue_date", "id"], ascending=False, na_position="last")
    return {"bills": [{"id": int(r.id), "utility": r.utility, "provider": r.provider, "number": text(r.invoice_no),
                       "note": text(r.note), "date": iso(r.issue_date),
                       "amount": None if pd.isna(r.amount_gross) else float(r.amount_gross),
                       "partial": r.status == "partial", "pdf": bool(text(r.pdf_path))} for r in rows.itertuples()]}


def bill_row(bill_id):
    with db.conn() as c:
        row = c.execute("SELECT * FROM bills WHERE id=?", [int(bill_id)]).fetchone()
    if not row:
        raise ValueError("Nie ma takiej faktury.")
    return dict(row)


def bill_page(bill_id):
    row = bill_row(bill_id)
    return {"bill": {k: row[k] for k in ["id", *EDIT_COLS]}, "pdf": safe_pdf(row["pdf_path"]) is not None}


def add_page():
    bills, _ = load()
    waiting = bills[bills["pdf_path"].isna() & bills["source"].fillna("").str.startswith("mail-")]
    return {"waiting": [f"{r.invoice_no} ({iso(r.issue_date) or 'bez daty'})" for r in waiting.itertuples()],
            "today": date.today().isoformat()}


def bill_values(body):
    if body.get("utility") not in stats.UTILITIES:
        raise ValueError("Wybierz rodzaj faktury.")
    clip = lambda k: str(body.get(k) or "").strip()[:200] or None  # noqa: E731
    return {"provider": clip("provider") or invoices.DEFAULT_PROVIDER[body["utility"]], "utility": body["utility"],
            "invoice_no": clip("invoice_no"), "issue_date": day(body.get("issue_date"), "Data wystawienia"),
            "period_start": day(body.get("period_start"), "Okres od"),
            "period_end": day(body.get("period_end"), "Okres do"),
            "amount_gross": number(body.get("amount_gross"), "Kwota"),
            "consumption": number(body.get("consumption"), "Zużycie"), "unit": clip("unit"), "note": clip("note")}


def bill_save(body):
    bill_row(body["id"])
    try:
        db.update_bill(int(body["id"]), **bill_values(body))
    except db.sqlite3.IntegrityError:
        raise ValueError("Faktura o tym numerze i dostawcy już istnieje.")
    return "Zapisano fakturę."


def bill_add(body):
    v = bill_values(body)
    if v["utility"] == "paliwo":
        raise ValueError("Tankowania dodaje się w aplikacji Tankowania.")
    if v["amount_gross"] is None:
        raise ValueError("Podaj kwotę.")
    v["issue_date"] = v["issue_date"] or date.today().isoformat()
    if not db.add_bill(**v, source="manual"):
        raise ValueError("Faktura o tym numerze i dostawcy już istnieje.")
    return "Dodano fakturę."


def bill_delete(body):
    db.delete_bill(bill_row(body["id"])["id"])
    return "Usunięto fakturę."


def upload(data, filename, hint):
    if hint not in invoices.DEFAULT_PROVIDER:
        raise ValueError("Zły rodzaj faktury.")
    row = invoices.ingest(data, filename[:150], hint, Path(os.environ.get("PDF_DIR", "/pdf")))
    return {"row": row}


def attach(data, bill_id):
    row = bill_row(bill_id)
    if not data.startswith(b"%PDF"):
        raise ValueError("To nie jest plik PDF.")
    base = re.sub(r"[^A-Za-z0-9_-]+", "_", row["invoice_no"] or f"id{row['id']}")
    target = Path(os.environ.get("PDF_DIR", "/pdf")) / row["utility"] / f"{base}.pdf"
    if target.exists() and target.read_bytes() != data:
        target = target.with_name(f"{base}_{row['id']}.pdf")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    db.set_pdf(row["id"], target)
    return {"message": "PDF dołączony do faktury."}


def reparse(body):
    utility = body.get("utility") if body.get("utility") in stats.UTILITIES else None
    return {"rows": invoices.reparse_all(utility)}


def import_csv(data):
    df = pd.read_csv(io.BytesIO(data), dtype=str)
    added = skipped = 0
    for rec in df.to_dict("records"):
        rec = {k: (None if pd.isna(v) else v) for k, v in rec.items()}
        if rec.get("utility") not in ("prad", "gaz", "woda"):
            skipped += 1
            continue
        rec["provider"] = rec.get("provider") or invoices.DEFAULT_PROVIDER[rec["utility"]]
        for k in ("amount_gross", "consumption"):
            if rec.get(k) is not None:
                rec[k] = float(str(rec[k]).replace(",", "."))
        ok = db.add_bill(**{k: v for k, v in rec.items() if k in db.FIELDS and k != "source"}, source="csv")
        added += ok
        skipped += not ok
    return {"message": f"Zaimportowano {added}, pominięto {skipped}."}


def import_page():
    current = fuel.tankowania()
    return {"history": [f"{h['vehicle']}: {h['n']} zakupów, {h['first']} – {h['last']}, {money(h['amount'])}"
                        for h in fuel.history_summary()],
            "tankowania": None if current is None else len(current)}


def import_drivvo(data):
    added, skipped = fuel.import_drivvo(data)
    return {"message": f"Historia paliwa: dodano {added}, już było {skipped}."}


def history_delete(body):
    fuel.delete_history()
    return "Usunięto historię paliwa."


# ---------- subskrypcje i koszty okresowe ----------
def sub_list(df):
    out = []
    for r in df.itertuples():
        due = subscriptions.next_due(r.next_date, r.cycle)
        out.append({"id": int(r.id), "name": r.name, "amount": float(r.amount), "cycle": r.cycle,
                    "cycle_name": subscriptions.CYCLES[r.cycle], "next_date": iso(r.next_date), "due": iso(due),
                    "active": bool(r.active), "note": text(r.note),
                    "monthly": subscriptions.monthly_equiv(r.amount, r.cycle)})
    return out


def subs_page():
    _, sav = load()
    everything = subscriptions.load()
    subs = everything[everything["category"] == "sub"]
    s = subscriptions.summary(subs)
    periodic = subscriptions.periodic_summary(
        subscriptions.periodic_table(everything[everything["category"] == "periodic"]))["monthly"]
    media = media_month(sav)
    fuel_avg = budget.fuel_monthly()
    parts = [("Subskrypcje", s["monthly"]), ("Koszty roczne (rata)", periodic), ("Media", media),
             ("Raty kredytów", loans.monthly_total()), ("Skarbonka", piggy.amount())]
    total = sum(v for _, v in parts)
    rows = [[n, money(v, 2), money(v * 12)] for n, v in parts + [("Razem", total), ("Paliwo", fuel_avg),
                                                                 ("Razem z paliwem", total + fuel_avg)]]
    up = subscriptions.upcoming(subs, days=30)
    blocks = [table("Stałe wydatki razem", ["", "Miesięcznie", "Rocznie"], rows)]
    if not up.empty:
        blocks.append(table("Najbliższe 30 dni", ["Data", "Subskrypcja", "Kwota"],
                            [[iso(r.date), r.name, money(r.amount, 2)] for r in up.itertuples()],
                            f"Razem: {money(float(up['amount'].sum()), 2)}"))
    return {"head": [tiles(("Miesięcznie", money(s["monthly"], 2)), ("Rocznie", money(s["yearly"])))], "blocks": blocks,
            "items": sub_list(subs), "cycles": {k: subscriptions.CYCLES[k] for k in subscriptions.SUB_CYCLES}}


def periodic_page():
    df = subscriptions.load("periodic")
    tbl = subscriptions.periodic_table(df)
    summ = subscriptions.periodic_summary(tbl)
    f = accounts.fund()
    buffer, horizon = float(db.get_setting("periodic_buffer", 0.0)), int(db.get_setting("periodic_horizon", 12))
    pool = f["balance"]
    plan = subscriptions.fund_plan(df, pool, buffer, horizon_months=horizon)
    head = [tiles((f"Odkładaj miesięcznie", money(plan["monthly"], 2), f"plan na {horizon} mies."),
                  ("Odłożono", money(pool), "z wpłatami" if f["paid"] else ""),
                  ("Powinno być dziś", money(summ["target_now"]), f"różnica {pool - summ['target_now']:+.0f} zł"),
                  ("Średnia rata", money(summ["monthly"], 2)),
                  (f"Do zapłaty w {horizon} mies.", money(plan["total_due"])),
                  ("Pokrycie z odłożonych", f"{min(100, pool / plan['total_due'] * 100):.0f}%" if plan["total_due"] else "–"))]
    blocks = []
    if plan["binding"] is not None:
        b = plan["binding"]
        blocks.append(note(f"Najtrudniejszy termin: {iso(b['date'])} ({b['name']}), do tego dnia płatności łącznie "
                           f"{money(b['cum'])}."))
    elif plan["total_due"]:
        blocks.append(note("Odłożona kwota wystarcza na wszystkie płatności w tym okresie.", "good"))
    sch = plan["schedule"]
    if not sch.empty:
        blocks.append(table("Harmonogram", ["Termin", "Kwota", "Zostanie"],
                            [[f"{iso(r.date)} {r.name}", money(r.amount), money(r.after)] for r in sch.itertuples()],
                            "Zostanie = odłożone i wpłaty minus płatności do tego dnia."))
    if not tbl.empty:
        blocks.append(table("Na poszczególne koszty", ["Koszt", "Rata", "Do terminu", "Na dziś"],
                            [[r.name, money(r.monthly), money(r.to_due), money(r.target_now)] for r in tbl.itertuples()],
                            "Rata: kwota przez długość cyklu. Do terminu: miesięcznie, gdyby zbierać od zera."))
    return {"head": head, "blocks": blocks, "items": sub_list(df), "pool": round(pool, 2), "buffer": buffer, "horizon": horizon,
            "cycles": {k: subscriptions.CYCLES[k] for k in subscriptions.PERIODIC_CYCLES}}


def sub_save(body):
    category = "periodic" if body.get("category") == "periodic" else "sub"
    name, amount = str(body.get("name") or "")[:80], number(body.get("amount"), "Kwota", True)
    next_date, memo = day(body.get("next_date"), "Termin"), str(body.get("note") or "")[:120]
    active = bool(body.get("active"))
    if body.get("id"):
        subscriptions.update(int(body["id"]), name=name, amount=amount, cycle=body.get("cycle"), next_date=next_date,
                             active=active, note=memo)
    else:
        subscriptions.add(name, amount, body.get("cycle"), next_date, memo, active, category)
    return "Zapisano."


def sub_delete(body):
    subscriptions.delete(int(body["id"]))
    return "Usunięto."


def periodic_settings(body):
    horizon = int(body.get("horizon") or 12)
    pool = number(body.get("pool"), "Odłożono") or 0.0
    buffer = number(body.get("buffer"), "Zapas") or 0.0
    if pool < 0 or buffer < 0 or horizon not in (6, 12, 18, 24, 36):
        raise ValueError("Wartości muszą być nieujemne.")
    if abs(pool - accounts.fund()["balance"]) >= 0.01:      # nie ruszaj stanu, gdy zmieniono tylko plan
        accounts.set_fund(pool)
    db.set_setting("periodic_buffer", buffer)
    db.set_setting("periodic_horizon", horizon)
    return "Zapisano ustawienia planu."


# ---------- kredyty ----------
def loans_page():
    out = []
    for loan in loans.load():
        s = loans.state(loan)
        nxt = s["next"]
        rows = [["Następna rata", f"{money(nxt['amount'], 2)} · {nxt['date']:%d.%m.%Y}" if nxt else "spłacony"]]
        if loan["kind"] == "interest":
            if nxt:
                rows.append(["W tym odsetki / kapitał", f"{money(nxt['interest'])} / {money(nxt['capital'])}"])
            rows += [["Pozostały kapitał", money(s["capital"], 2)], ["Odsetki naliczone dziś", money(s["interest"], 2)],
                     ["Odsetki do końca", money(s["interest_left"])],
                     ["Oprocentowanie", num(loan["rate"], 2, "%") + (f" · RRSO {num(loan['rrso'], 2, '%')}" if loan["rrso"] else "")]]
        rows += [["Pozostało rat", str(s["left"])], ["Ostatnia rata", f"{s['end']:%m.%Y}" if s["end"] else "–"]]
        out.append({**{k: loan[k] for k in ("id", "name", "kind", "day", "end_date", "rate", "rrso", "next_date")},
                    "installment": round(nxt["amount"], 2) if nxt and s["left"] > 1 else loan["installment"],
                    "balance": s["balance"], "rows": rows,
                    # formularz aktualizacji podpowiada wartości przeliczone na dziś
                    "remaining": None if loan["remaining"] is None else round(s["balance"], 2),
                    "capital": None if s["capital"] is None else round(s["capital"], 2),
                    "interest": None if s["interest"] is None else round(s["interest"], 2),
                    "count": s["left"], "next_date": nxt["date"].isoformat() if nxt else loan["next_date"]})
    return {"loans": out, "total": sum(x["balance"] for x in out), "monthly": loans.monthly_total()}


def loan_page(loan_id, lump="", monthly=""):
    loan = loans.get(int(loan_id))
    s = loans.state(loan)
    lump, monthly = number(lump, "Nadpłata jednorazowa"), number(monthly, "Kwota miesięczna")
    calc = loans.calculator(loan, lump, monthly) if loan["kind"] == "interest" else None
    blocks = []
    if calc:
        base = calc["base"]
        when = lambda d: f"{d:%m.%Y}"  # noqa: E731
        months = lambda n: f"{n // 12} l. {n % 12} mies." if n >= 12 else f"{n} mies."  # noqa: E731
        blocks.append(table("Bez nadpłat", ["", ""], [["Rata", money(base["installment"], 2)],
                      ["Koniec", when(base["end"])], ["Odsetki do zapłaty", money(base["interest"])]]))
        if calc["lump"]:
            t, i = calc["lump"]["term"], calc["lump"]["installment"]
            blocks.append(table(f"Jednorazowo {money(lump)} dziś", ["", "Krótszy okres", "Niższa rata"], [
                ["Rata", money(t["installment"]), money(i["installment"])],
                ["Koniec", when(t["end"]), when(i["end"])],
                ["Szybciej o", months(t["months"]), "–"],
                ["Oszczędzasz", money(t["saved"]), money(i["saved"])]]))
        if calc["monthly"]:
            every = calc["monthly"]["every"]
            best = every[1]
            blocks.append(table(f"Co miesiąc łącznie {money(monthly)}", ["", ""], [
                ["Koniec", when(best["end"])], ["Szybciej o", months(best["months"])],
                ["Oszczędzasz na odsetkach", money(best["saved"])]],
                f"Płacisz co miesiąc tę samą kwotę. Jeśli bank po nadpłacie obniży ratę, nadpłacaj różnicę do tej kwoty."))
            label = {1: "co miesiąc", 3: "co 3 miesiące", 6: "co pół roku", 12: "raz w roku"}
            blocks.append(table("Te same pieniądze, inna częstotliwość", ["Nadpłata", "Oszczędność", "Koniec"],
                          [[label[n], money(r["saved"]), when(r["end"])] for n, r in every.items()],
                          "Im wcześniej pieniądze trafią do banku, tym mniej odsetek. Sprawdź w umowie, czy bank "
                          "nie pobiera prowizji za nadpłatę."))
        elif monthly:
            blocks.append(note(f"Kwota miesięczna musi być większa niż rata {money(base['installment'], 2)}."))
    payments = [{"id": p["id"], "date": p["date"], "amount": p["amount"], "counted": bool(p["counted"]),
                 "label": "rata" if p["kind"] == "rata" else
                 "nadpłata · " + ("niższa rata" if p["effect"] == "installment" else "krótszy okres")}
                for p in reversed(loan["payments"])]
    return {"id": loan["id"], "name": loan["name"], "balance": s["balance"], "capital": s["capital"],
            "interest": s["interest"], "payments": payments, "blocks": blocks, "today": date.today().isoformat(),
            "lump": lump, "monthly": monthly,
            # podpowiedz skutek jak przy ostatniej nadpłacie; zwykle bank obniża ratę
            "effect": next((p["effect"] for p in reversed(loan["payments"]) if p["effect"]), "installment")}


def loan_payment_add(body):
    loans.add_payment(int(body["id"]), day(body.get("date"), "Data"), number(body.get("amount"), "Kwota"),
                      "rata" if body.get("type") == "rata" else "extra", body.get("type"))
    return "Zapisano wpłatę."


def loan_payment_delete(body):
    loans.delete_payment(int(body["id"]))
    return "Usunięto wpłatę."


def loan_save(body):
    value = lambda k, label: number(body.get(k), label)  # noqa: E731
    loans.save({"name": str(body.get("name") or "").strip()[:80], "kind": body.get("kind"),
                "installment": value("installment", "Rata"), "end_date": day(body.get("end_date"), "Data ostatniej raty"),
                "remaining": value("remaining", "Kwota do spłaty"), "capital": value("capital", "Kapitał"),
                "interest": value("interest", "Odsetki"), "rate": value("rate", "Oprocentowanie"),
                "rrso": value("rrso", "RRSO"), "count": value("count", "Liczba rat"),
                "next_date": day(body.get("next_date"), "Następna spłata"),
                "as_of": day(body.get("as_of"), "Stan na dzień"),
                "day": value("day", "Dzień spłaty")}, int(body["id"]) if body.get("id") else None)
    return "Zapisano kredyt."


def loan_delete(body):
    loans.delete(int(body["id"]))
    return "Usunięto kredyt."


# ---------- ustawienia ----------
def settings_page():
    current = pd.Period(pd.Timestamp.today(), "M")
    return {"track_start": str(checklist.tracking_start()),
            "months": [str(m) for m in pd.period_range(current - 12, current, freq="M")][::-1]}


def settings_save(body):
    checklist.set_tracking_start(pd.Period(body["track_start"], "M"))
    return "Zapisano ustawienia."


# ---------- skarbonka ----------
def piggy_page():
    box = piggy.get() or {}
    dates = piggy.deposits()
    ops = piggy.operations()
    blocks = []
    if dates:
        points = sorted({d.isoformat() for d in dates} | {o["date"] for o in ops})
        should, real = [], []
        for p in points:
            plan = sum(1 for d in dates if d.isoformat() <= p) * piggy.amount()
            spent = sum(o["amount"] for o in ops if o["kind"] == "spend" and o["date"] <= p)
            should.append(plan - spent)
            real.append(plan - spent + sum(o["amount"] for o in ops if o["kind"] != "spend" and o["date"] <= p))
        frame = pd.DataFrame({"jest": real, "powinno": should}, index=pd.to_datetime(points))
        blocks.append(chart("lines", "Saldo skarbonki", frame, {"jest": "jest", "powinno": "powinno być"},
                            {"jest": "#4f7cff", "powinno": "#ffb020"}))
    label = {"spend": "wydane na cel", "adjust": "korekta stanu"}
    history = [{"id": o["id"], "date": o["date"],
                "amount": -o["amount"] if o["kind"] == "spend" else o["amount"],
                "label": label.get(o["kind"], "wypłata" if o["amount"] < 0 else "zwrot / dopłata")
                + (f" · {o['note']}" if o["note"] else "")} for o in ops]
    return {"amount": box.get("amount"), "day": box.get("day", 10), "from": piggy.start() or date.today().isoformat(),
            "balance": piggy.balance(), "target": piggy.target() if box else 0.0, "count": len(dates),
            "history": history, "blocks": blocks, "today": date.today().isoformat()}


def piggy_op(body):
    piggy.add(body.get("kind"), number(body.get("amount"), "Kwota"), day(body.get("date"), "Data")
              or date.today().isoformat(), str(body.get("note") or "").strip())
    return "Zapisano."


def piggy_delete(body):
    piggy.delete(int(body["id"]))
    return "Usunięto."


# ---------- paliwo ----------
def fuel_page():
    plan, average = budget.declared("paliwo"), fuel.average()
    status = fuel.month_status(plan)
    blocks = [tiles(("W tym miesiącu", money(status["spent"]), f"{num(status['liters'], 1)} l · {status['count']} tank."),
                    ("Prognoza miesięczna", money(average, 2), "jak w Tankowaniach"))]
    for v in fuel.vehicles():
        last = v["last"]
        rows = [["Ostatnie tankowanie", f"{date.fromisoformat(last['date'][:10]):%d.%m} · {money(last['total'], 2)}"],
                ["Litry i cena", f"{num(last.get('liters'), 1)} l · {num(v['price'], 2)} zł/l"]]
        rows += [[f"Spalanie {kind}".strip(), f"{num(value, 1)} l/100 km"] for kind, value in v["consumption"].items()]
        if v["gap"]:
            rows.append(["Tankujesz co", f"{v['gap']:.0f} dni"])
            rows.append(["Następne ok.", f"{v['next']:%d.%m.%Y}"])
        blocks.append(table(v["name"], ["", ""], rows))
    current = fuel.tankowania()
    if current is None or current.empty:
        blocks.append(note("Nie widzę danych z aplikacji Tankowania."))
    else:
        monthly = stats.monthly_costs(current)
        blocks.append(chart("bars", "Wydatki w miesiącach", monthly[["paliwo"]].tail(12), {"paliwo": "Paliwo"},
                            {"paliwo": COLORS["paliwo"]}))
    own = [{"id": e["id"], "date": e["date"], "amount": e["amount"], "note": e["note"] or "własny wydatek"}
           for e in fuel.extras()[:20]]
    return {"extras": own, "today": date.today().isoformat(), "available": status["available"],
            "plan": plan, "left": status["left"], "enough": status["enough"], "text": fuel.status_text(status),
            "missing": status["missing"], "blocks": blocks}


def fuel_extra_add(body):
    fuel.add_extra(number(body.get("amount"), "Kwota"), day(body.get("date"), "Data") or date.today().isoformat(),
                   str(body.get("note") or "").strip())
    return "Dodano wydatek."


def fuel_extra_delete(body):
    fuel.delete_extra(int(body["id"]))
    return "Usunięto."


# ---------- limity i powiadomienia ----------
def budget_page():
    bills, _ = load()
    cfg = budget.config()
    look = budget.outlook(bills)
    blocks = [note(text_, "bad") for _, text_ in budget.alerts(bills)] \
        or [note("Nic nie przekracza deklarowanych kwot.", "good")]
    blocks.append(table("Plan i szacunek", ["", "Deklaruję", "Szacunek/mies.", "Za 3 mies."],
                        [[budget.NAMES[u], money(o["declared"]) if o["declared"] else "–",
                          money(o["month"]) if o["month"] else "–", money(o["ahead"]) if o["ahead"] else "–"]
                         for u, o in look.items()],
                        "Za 3 miesiące: te same miesiące rok wcześniej, skorygowane o ostatni trend."))
    fields = {u: cfg.get(u) for u in budget.NAMES}
    hints = {u: (accounts.rule(u) or {}).get("amount") for u in accounts.NAMES}
    return {"blocks": blocks, "values": fields, "hints": hints, "yoy": cfg["yoy"], "notify": cfg["notify"],
            "services": budget.services()}


def budget_save(body):
    budget.save({u: number(body.get(u), budget.NAMES[u]) for u in budget.NAMES},
                int(number(body.get("yoy"), "Próg") or 0), str(body.get("notify") or ""))
    return "Zapisano limity."


def budget_test(body):
    budget.send("Powiadomienie testowe z aplikacji Rachunki.")
    return "Wysłano powiadomienie testowe."


def piggy_save(body):
    piggy.save(number(body.get("amount"), "Kwota"), int(number(body.get("day"), "Dzień") or 0),
               day(body.get("from"), "Liczona od"))
    return "Zapisano skarbonkę."


ACTIONS = {"fuel-extra-add": fuel_extra_add, "fuel-extra-delete": fuel_extra_delete, "piggy-op": piggy_op, "piggy-delete": piggy_delete, "budget-save": budget_save, "budget-test": budget_test, "piggy-save": piggy_save, "fund-set": fund_set, "loan-payment-add": loan_payment_add, "loan-payment-delete": loan_payment_delete, "loan-save": loan_save, "loan-delete": loan_delete, "deposit-add": deposit_add, "deposit-delete": deposit_delete, "deposit-rule": deposit_rule,
           "reading-add": reading_add, "reading-delete": reading_delete, "meter-sensor": meter_sensor,
           "history-delete": history_delete, "bill-save": bill_save, "bill-add": bill_add, "bill-delete": bill_delete,
           "sub-save": sub_save, "sub-delete": sub_delete, "periodic-settings": periodic_settings,
           "settings": settings_save}
