"""Nowy interfejs Rachunków. Mały serwer HTTP nad tą samą bazą i logiką,
której używa stary panel. Słucha tylko lokalnie; z zewnątrz dostępny przez nginx i ingress Home Assistant."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote

import pandas as pd

from app import accounts, budget, checklist, db, fuel, heat, loans, meter, pages, piggy, stats, subscriptions
from app.version import VERSION

STATIC = Path(__file__).parent / "static"
FILES = {"": ("index.html", "text/html"), "pages.js": ("pages.js", "text/javascript")}
GETS = {"start": lambda q: start_view(), "month": lambda q: month_view(q["m"]),
        "stats": lambda q: pages.stats_page(q.get("tab", ""), q.get("period", "")),
        "bills": lambda q: pages.bills_page(), "bill": lambda q: pages.bill_page(q["id"]),
        "add": lambda q: pages.add_page(), "loans": lambda q: pages.loans_page(), "piggy": lambda q: pages.piggy_page(), "fuel": lambda q: pages.fuel_page(), "budget": lambda q: pages.budget_page(), "breakdown": lambda q: pages.breakdown_page(q["id"]),
        "loan": lambda q: pages.loan_page(q["id"], q.get("lump", ""), q.get("monthly", "")), "account": lambda q: pages.account_page(q["id"]), "meter": lambda q: pages.meter_page(), "heat": lambda q: pages.heat_page(), "import": lambda q: pages.import_page(), "subs": lambda q: pages.subs_page(),
        "periodic": lambda q: pages.periodic_page(), "settings": lambda q: pages.settings_page()}


def context():
    """Faktury, subskrypcje i średnie potrzebne obu ekranom."""
    with db.conn() as c:
        bills = stats.load_bills(c)
    sav = stats.suggested_savings(bills) if not bills.empty else None
    estimates = {u: float(sav.loc[sav["utility"] == u, "per_month"].iloc[0]) for u in ("prad", "gaz", "woda")} \
        if sav is not None else {}
    return bills, subscriptions.load(), estimates


def items(rows, bills):
    """Pozycje karty miesiąca w postaci dla przeglądarki."""
    utility = {f"bill:{r.id}": r.utility for r in bills.itertuples()}
    out = []
    for r in rows.itertuples():
        prefix = r.key.split(":")[0]
        kind = utility.get(r.key) or (r.key.split(":")[1] if prefix == "est" else
                                      {"sub": "sub", "per": "per", "loan": "loan", "save": "save", "fund": "per", "fuelbudget": "paliwo"}.get(prefix, "man"))
        name = stats.UTILITIES.get(kind, r.name)
        due = None if r.due is None or pd.isna(r.due) else pd.Timestamp(r.due).date().isoformat()
        if prefix == "bill":
            info = " · ".join(x for x in (r.name.split("faktura", 1)[-1].strip(), r.detail) if x)
        elif prefix == "est":
            info = "szacunek, faktury jeszcze nie ma"
        else:
            info = r.detail or r.kind
        out.append({"key": r.key, "type": kind, "name": name, "info": info, "amount": float(r.amount), "due": due,
                    "bill": prefix == "bill", "estimated": bool(r.estimated), "settled": bool(r.settled),
                    "paid": bool(r.paid), "manual_id": int(r.key.split(":")[1]) if prefix == "man" else None})
    return out


def with_meter(month, bills, estimates):
    """W bieżącym miesiącu szacunek prądu bierzemy z licznika w domu, jeśli się da."""
    if month != pd.Period(pd.Timestamp.today(), "M") or bills.empty:
        return estimates, None
    now = meter.estimate(bills).get("month")
    if not now or now["cost"] is None:
        return estimates, None
    return {**estimates, "prad": round(now["cost"], 2)}, f"szacunek z licznika: ok. {now['kwh']:.0f} kWh"


def month_view(month):
    bills, subs, estimates = context()
    month = pd.Period(month, "M")
    estimates, from_meter = with_meter(month, bills, estimates)
    rows = checklist.build(month, bills, subs, estimates)
    out = items(rows, bills)
    for i in out:
        if i["key"] == "est:prad" and from_meter:
            i["info"] = from_meter
    out.sort(key=lambda i: (i["due"] is None, i["due"] or ""))     # wg dat, bez daty na końcu
    return {"month": str(month), "items": out, "totals": checklist.totals(rows)}


def fuel_row():
    """Wiersz paliwa na Starcie; None, gdy nie ma ani danych z Tankowań, ani limitu."""
    plan = budget.declared("paliwo")
    average = fuel.average()
    if not plan and average is None:
        return None
    s = fuel.month_status(plan)
    return {"plan": plan, "average": average, "text": fuel.status_text(s), "left": s["left"], "enough": s["enough"]}


def start_view():
    bills, subs_all, estimates = context()
    today = pd.Timestamp.today()
    month = pd.Period(today, "M")
    totals = checklist.totals(checklist.build(month, bills, subs_all, with_meter(month, bills, estimates)[0]))
    overdue = checklist.unpaid_previous(month, bills, subs_all, estimates, start=checklist.tracking_start())

    subs = subs_all[subs_all["category"] == "sub"]
    periodic = subs_all[subs_all["category"] == "periodic"]
    media = float(sum(estimates.values()))
    fixed = media + subscriptions.summary(subs)["monthly"] \
        + subscriptions.periodic_summary(subscriptions.periodic_table(periodic))["monthly"] + loans.monthly_total() + piggy.amount()

    balances, waiting, partial = [], [], 0
    if not bills.empty:
        mail = bills[bills["pdf_path"].isna() & bills["source"].fillna("").str.startswith("mail-")]
        waiting = [str(x) for x in mail["invoice_no"]]
        partial = int((bills["status"] == "partial").sum())

    for utility, owner in accounts.NAMES.items():
        state = accounts.state(bills, utility) if not bills.empty else None
        balances.append({"type": utility, "name": owner, "value": state and state["balance"],
                         "paid": state and state["paid"], "date": state and state["invoice_date"]})

    table = subscriptions.periodic_table(periodic)
    f = accounts.fund()
    fund = None if table.empty and not f["balance"] else {
        "value": f["balance"], "target": subscriptions.periodic_summary(table)["target_now"],
        "monthly": subscriptions.periodic_summary(table)["monthly"]}

    upcoming = [{"type": "per" if r.category == "periodic" else "sub", "name": r.name, "amount": float(r.amount), "date": r.date.date().isoformat(),
                 "days": (r.date - today.normalize()).days}
                for r in subscriptions.upcoming(subs_all, days=30).head(10).itertuples()]
    upcoming += [{"type": "loan", "name": u["name"], "amount": u["amount"], "date": u["date"].isoformat(),
                  "days": (u["date"] - today.date()).days} for u in loans.upcoming(days=30)]
    box = piggy.in_month(month)
    if box and box[0] < today.date():
        box = piggy.in_month(month + 1)
    if box and (box[0] - today.date()).days <= 30:
        upcoming.append({"type": "save", "name": "Skarbonka", "amount": box[1], "date": box[0].isoformat(),
                         "days": (box[0] - today.date()).days})
    upcoming = sorted(upcoming, key=lambda u: u["date"])[:10]
    fuel_avg = fuel.average()
    states = [loans.state(x) for x in loans.load()]
    debt = {"balance": sum(s["balance"] for s in states), "monthly": loans.monthly_total(),
            "count": sum(1 for s in states if s["next"])}
    return {"loans": debt, "month": str(month), "totals": totals, "savings": media, "fixed": fixed + budget.fuel_monthly(),
            "tank": fuel_row(),
            "fuel": fuel_avg, "balances": balances, "piggy": {"balance": piggy.balance(), "amount": piggy.amount(),
                                          "target": piggy.target() if piggy.amount() else 0.0},
            "alerts": [t for _, t in budget.alerts(bills)], "fund": fund, "upcoming": upcoming,
            "overdue": {"count": len(overdue), "amount": float(overdue["amount"].sum()),
                        "month": None if overdue.empty else str(overdue["month"].min())},
            "waiting": waiting, "partial": partial, "version": VERSION}


def set_paid(body):
    month = str(pd.Period(body["month"], "M"))
    if body["key"] not in {i["key"] for i in month_view(month)["items"]}:
        raise ValueError("Nie ma takiej pozycji.")
    if body["key"].startswith("fund:"):
        accounts.fund_tick(month, bool(body["paid"]))
    checklist.set_paid(month, body["key"], bool(body["paid"]))
    return month


def manual_add(body):
    month = str(pd.Period(body["month"], "M"))
    try:
        amount = float(str(body.get("amount")).replace(",", ".").replace(" ", ""))
    except ValueError:
        raise ValueError("Podaj kwotę.")
    if not 0 <= amount < 10_000_000:
        raise ValueError("Podaj kwotę.")
    checklist.add_manual(month, str(body.get("name") or "")[:80], amount, str(body.get("note") or "")[:120])
    return month


def manual_delete(body):
    checklist.delete_manual(int(body["id"]))
    return str(pd.Period(body["month"], "M"))


MONTH_ACTIONS = {"paid": set_paid, "manual": manual_add, "manual-delete": manual_delete}



class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, mime="application/json", headers=()):
        raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False, default=str).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", mime if mime == "application/pdf" else mime + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            for name, value in headers:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):      # przeglądarka przeszła dalej
            pass

    def route(self):
        path, _, query = self.path.partition("?")
        path = path.lstrip("/")
        return path, {k: v[0] for k, v in parse_qs(query).items()}

    def do_GET(self):
        path, q = self.route()
        try:
            if path in FILES:
                name, mime = FILES[path]
                self.send(200, (STATIC / name).read_bytes(), mime)
            elif path == "api/pdf":
                pdf = pages.safe_pdf(pages.bill_row(q["id"])["pdf_path"])
                if not pdf:
                    return self.send(404, {"error": "Brak pliku PDF."})
                self.send(200, pdf.read_bytes(), "application/pdf",
                          [("Content-Disposition", f"attachment; filename*=UTF-8''{quote(pdf.name)}")])
            elif path.startswith("api/") and path[4:] in GETS:
                self.send(200, GETS[path[4:]](q))
            else:
                self.send(404, {"error": "not found"})
        except (ValueError, KeyError) as e:
            self.send(400, {"error": str(e)})

    def do_POST(self):
        path, q = self.route()
        name = path.removeprefix("api/")
        size = int(self.headers.get("Content-Length") or 0)
        kind = self.headers.get("Content-Type", "").split(";")[0]
        # Zwykły formularz z obcej strony nie potrafi wysłać żadnego z tych typów treści.
        wanted = {"upload": "application/pdf", "attach": "application/pdf", "csv": "text/csv", "drivvo": "text/csv"}.get(name, "application/json")
        if kind != wanted or size > (50_000_000 if wanted != "application/json" else 20_000):
            return self.send(400, {"error": "Złe żądanie albo plik jest za duży."})
        try:
            data = self.rfile.read(size)
            if name == "upload":
                result = pages.upload(data, unquote(self.headers.get("X-Filename", "faktura.pdf")), q.get("hint", "prad"))
            elif name == "attach":
                result = pages.attach(data, q["id"])
            elif name == "csv":
                result = pages.import_csv(data)
            elif name == "drivvo":
                result = pages.import_drivvo(data)
            elif name == "reparse":
                result = pages.reparse(json.loads(data))
            elif name in MONTH_ACTIONS:
                result = month_view(MONTH_ACTIONS[name](json.loads(data)))
            elif name in pages.ACTIONS:
                result = {"message": pages.ACTIONS[name](json.loads(data))}
            else:
                return self.send(404, {"error": "not found"})
        except (ValueError, KeyError, TypeError, IndexError) as e:
            return self.send(400, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            print(f"web: {name}: {e!r}", flush=True)
            return self.send(500, {"error": "Nie udało się wykonać operacji."})
        self.send(200, result)

    def log_message(self, *args):
        pass


def main():
    threading.Thread(target=budget.loop, args=(lambda: context()[0],), daemon=True).start()
    threading.Thread(target=heat.loop, args=(lambda: context()[0],), daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("WEB_PORT", "8600"))), Handler).serve_forever()


if __name__ == "__main__":
    main()
