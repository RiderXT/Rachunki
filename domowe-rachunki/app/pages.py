"""Ekrany Faktury, Statystyki i Więcej nowego interfejsu: dane dla przeglądarki i zapisy.
Statystyki są opisane jako lista klocków (kafle, wykres, tabela, uwaga), które strona tylko rysuje."""
import io
import os
import re
from datetime import date
from pathlib import Path

import pandas as pd

from app import checklist, db, fuel_manual, invoices, stats, subscriptions

MONTHS = "sty lut mar kwi maj cze lip sie wrz paź lis gru".split()
COLORS = {"prad": "#2a78d6", "gaz": "#eb6834", "woda": "#1baf7a", "paliwo": "#d99413"}
PALETTE = ["#4f7cff", "#eb6834", "#1baf7a", "#d99413", "#8b6fe8", "#c2568f", "#6b7688"]
FUEL_PRESETS = {"Ostatni miesiąc": ("months", 1), "Ostatnie 2 miesiące": ("months", 2),
                "Ostatnie 3 miesiące": ("months", 3), "Ostatnie 6 miesięcy": ("months", 6),
                "Ostatnie 12 miesięcy": ("months", 12), "Ostatnie 30 dni": ("days", 30)}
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


def fuel_now(bills):
    cfg = db.get_setting("fuel_period", stats.DEFAULT_FUEL_CFG)
    start, end = stats.fuel_window(cfg)
    return cfg, start, end, stats.fuel_stats(bills, start, end) if not bills.empty else None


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
    _, _, _, fuel = fuel_now(bills)
    fuel_avg = (fuel or {}).get("avg_month")
    out.append(tiles(("Media miesięcznie", money(media), "prąd, gaz, woda"),
                     ("Paliwo miesięcznie", money(fuel_avg), ""),
                     ("Media w policzonych miesiącach", money(float(sav[sav["utility"] != "paliwo"]["last_sum"].sum()))),
                     ("Liczba faktur", str(len(bills)))))
    monthly = stats.monthly_costs(bills)
    if not monthly.empty:
        out.append(chart("bars", "Koszty miesięczne", monthly.tail(12), stats.UTILITIES, COLORS))
    yearly = stats.yearly_costs(bills)
    if not yearly.empty:
        out.append(table("Koszty roczne", ["Rok"] + [stats.UTILITIES[u] for u in yearly.columns],
                         [[str(y)] + [num(v) for v in r] for y, r in zip(yearly.index, yearly.values)],
                         "Wg kalendarza, bieżący rok niepełny."))
    piggy = db.get_setting("piggy", {})
    since = piggy.get("from") or date(date.today().year, 1, 1).isoformat()
    paid_in = piggy.get("amount")
    bal = stats.savings_balance(bills, round(media) if paid_in is None else paid_in, since)
    if not bal.empty:
        out.append(chart("lines", "Saldo skarbonki", bal[["saldo"]], {"saldo": "wpłaty − faktury"},
                         note_=f"Wpłata {money(round(media) if paid_in is None else paid_in)} miesięcznie od {since}. "
                               "Zmienisz w Więcej → Ustawienia."))
    return out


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


def stats_utility(bills, sav, utility, period):
    """Prąd, gaz albo woda: konto u dostawcy, zużycie i koszty, struktura rachunku, ceny i prognoza."""
    out = []
    ub = bills[bills["utility"] == utility]
    done = stats.complete_months(ub) if not ub.empty else []
    if utility != "woda":
        hist = stats.balance_history(bills, utility)
        if not hist.empty:
            last = hist.iloc[-1]
            monthly = float(sav.loc[sav["utility"] == utility, "per_month"].iloc[0])
            cover = num(last["balance"] / monthly, 1, "mies.") if last["balance"] > 0 and monthly > 0 else "–"
            out.append(tiles(("Nadpłata" if last["balance"] >= 0 else "Zaległość", money(abs(last["balance"]), 2),
                              f"stan z {iso(last['date'])}"), ("Wystarczy na", cover)))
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
        out += [note(span)] + usage_blocks(daily, done, months, "m³", price, "Cena za m³ (bez opłat stałych)")
        return {"blocks": out, "periods": periods, "period": choice}
    daily = stats.usage_daily(ub, utility)
    out += [note(span)] + usage_blocks(daily, done, months, "kWh", stats.unit_price_series(ub, utility),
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
    fb = stats.fuel_bills(bills)
    if fb.empty:
        return {"blocks": [note("Brak tankowań. Dodaj je w zakładce Faktury → Dodaj → Tankowanie.")]}
    cfg, start, end, now = fuel_now(bills)
    years = sorted({int(y) for y in fb["issue_date"].dt.year}, reverse=True)
    periods = [[k, k] for k in FUEL_PRESETS] + [[f"Rok {y}", f"Rok {y}"] for y in years] + [["since", "Od wybranej daty"]]
    label = stats.fuel_window_label(cfg)
    res = {"periods": periods, "period": "since" if cfg.get("mode") == "since" else label,
           "since": cfg.get("since"), "fuel": True, "blocks": []}
    out = res["blocks"]
    if not now or now["avg_month"] is None:
        out.append(note("W wybranym okresie nie ma danych."))
        return res
    out.append(tiles(("Koszt paliwa", money(now["cost"], 2)), ("Średnio miesięcznie", money(now["avg_month"], 2)),
                     ("Tankowań", str(now["refuels"])), ("Średnio za tankowanie", money(now["avg_refuel"], 2))))
    if now["liters"]:
        out.append(tiles(("Litry", num(now["liters"], 0, "l")), ("Cena za litr", money(now["price_per_l"], 2))))
    with db.conn() as c:
        kinds = stats.fuel_by_kind_in(c, bills, now)
    if not kinds.empty:
        out.append(table("Wg rodzaju paliwa", ["Paliwo", "Litry", "Koszt"],
                         [[stats.FUEL_KINDS.get(k, k), num(r.liters, 1), money(r.cost, 2)] for k, r in kinds.iterrows()]))
    prev = stats.fuel_stats_prev_year(bills, start, end)
    if prev and prev["days"]:
        chg = lambda a, b: f"{(a / b - 1) * 100:+.0f}%" if b else "–"  # noqa: E731
        out.append(table("Rok do roku", ["", "Teraz", "Rok wcześniej", "Zmiana"], [
            ["Miesięcznie", money(now["avg_month"]), money(prev["avg_month"]), chg(now["avg_month"], prev["avg_month"])],
            ["Tankowań", str(now["refuels"]), str(prev["refuels"]), chg(now["refuels"], prev["refuels"])],
            ["Litry", num(now["liters"]), num(prev["liters"]), chg(now["liters"], prev["liters"])]]))
    monthly = stats.fuel_monthly_in(now)
    out.append(chart("bars", "Koszt miesięczny", monthly[["cost"]], {"cost": "Paliwo"}, {"cost": COLORS["paliwo"]},
                     note_="Pierwszy i ostatni miesiąc mogą być niepełne."))
    shown = now["bills"].sort_values("issue_date", ascending=False)
    out.append(table("Tankowania w okresie", ["Data", "Litry", "Kwota"],
                     [[f"{iso(r.issue_date)} {text(r.note)}", num(r.consumption, 1) if r.consumption > 0 else "–",
                       money(r.amount_gross, 2)] for r in shown.itertuples()]))
    return res


def stats_page(tab, period):
    bills, sav = load()
    if bills.empty:
        return {"blocks": [note("Brak danych. Dodaj pierwszą fakturę albo zaimportuj CSV.")]}
    if tab == "fuel":
        return stats_fuel(bills)
    if tab in ("prad", "gaz", "woda"):
        return stats_utility(bills, sav, tab, period)
    return {"blocks": stats_general(bills, sav)}


def set_fuel_period(body):
    value = body["period"]
    if value in FUEL_PRESETS:
        mode, n = FUEL_PRESETS[value]
        cfg = {"mode": mode, "n": n}
    elif value == "since":
        cfg = {"mode": "since", "since": day(body.get("since"), "Od dnia")
               or (date.today() - pd.Timedelta(days=30)).isoformat()}
    else:
        cfg = {"mode": "year", "year": int(value.split()[1])}
    db.set_setting("fuel_period", cfg)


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
            "fuel_kinds": stats.FUEL_KINDS, "last_kind": fuel_manual.last_kind(), "today": date.today().isoformat()}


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
    if v["amount_gross"] is None:
        raise ValueError("Podaj kwotę.")
    v["issue_date"] = v["issue_date"] or date.today().isoformat()
    if v["utility"] == "paliwo":        # paliwo to zakup jednego dnia
        v["period_start"] = v["period_start"] or v["issue_date"]
        v["period_end"] = v["period_end"] or v["issue_date"]
    if not db.add_bill(**v, source="manual"):
        raise ValueError("Faktura o tym numerze i dostawcy już istnieje.")
    return "Dodano fakturę."


def bill_delete(body):
    db.delete_bill(bill_row(body["id"])["id"])
    return "Usunięto fakturę."


def refuel(body):
    liters = number(body.get("liters"), "Litry", True)
    _, amount = fuel_manual.add_refuel(day(body.get("day"), "Data", True), liters, number(body.get("price"), "Cena"),
                                       number(body.get("total"), "Kwota"), body.get("kind") or "lpg",
                                       str(body.get("station") or "")[:80])
    return f"Dodano tankowanie: {money(amount, 2)}."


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
        if rec.get("utility") not in stats.UTILITIES:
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
    bills, sav = load()
    everything = subscriptions.load()
    subs = everything[everything["category"] == "sub"]
    s = subscriptions.summary(subs)
    periodic = subscriptions.periodic_summary(
        subscriptions.periodic_table(everything[everything["category"] == "periodic"]))["monthly"]
    media = media_month(sav)
    fuel = (fuel_now(bills)[3] or {}).get("avg_month") or 0.0
    parts = [("Subskrypcje", s["monthly"]), ("Koszty roczne (rata)", periodic), ("Media", media)]
    total = sum(v for _, v in parts)
    rows = [[n, money(v, 2), money(v * 12)] for n, v in parts + [("Razem", total), ("Paliwo", fuel),
                                                                 ("Razem z paliwem", total + fuel)]]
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
    pool_cfg = db.get_setting("periodic_pool", {"amount": 0.0, "as_of": None})
    buffer, horizon = float(db.get_setting("periodic_buffer", 0.0)), int(db.get_setting("periodic_horizon", 12))
    pool = float(pool_cfg["amount"])
    plan = subscriptions.fund_plan(df, pool, buffer, horizon_months=horizon)
    head = [tiles((f"Odkładaj miesięcznie", money(plan["monthly"], 2), f"plan na {horizon} mies."),
                  ("Odłożono", money(pool), f"stan z {pool_cfg['as_of']}" if pool_cfg.get("as_of") else ""),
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
    return {"head": head, "blocks": blocks, "items": sub_list(df), "pool": pool, "buffer": buffer, "horizon": horizon,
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
    db.set_setting("periodic_pool", {"amount": pool, "as_of": date.today().isoformat()})
    db.set_setting("periodic_buffer", buffer)
    db.set_setting("periodic_horizon", horizon)
    return "Zapisano ustawienia planu."


# ---------- ustawienia ----------
def settings_page():
    _, sav = load()
    piggy = db.get_setting("piggy", {})
    current = pd.Period(pd.Timestamp.today(), "M")
    return {"track_start": str(checklist.tracking_start()),
            "months": [str(m) for m in pd.period_range(current - 12, current, freq="M")][::-1],
            "piggy_amount": piggy.get("amount"), "piggy_default": round(media_month(sav)),
            "piggy_from": piggy.get("from") or date(date.today().year, 1, 1).isoformat()}


def settings_save(body):
    checklist.set_tracking_start(pd.Period(body["track_start"], "M"))
    amount = number(body.get("piggy_amount"), "Wpłata")
    db.set_setting("piggy", {"amount": amount, "from": day(body.get("piggy_from"), "Liczone od")})
    return "Zapisano ustawienia."


ACTIONS = {"fuel-period": set_fuel_period, "bill-save": bill_save, "bill-add": bill_add, "bill-delete": bill_delete,
           "refuel": refuel, "sub-save": sub_save, "sub-delete": sub_delete, "periodic-settings": periodic_settings,
           "settings": settings_save}
