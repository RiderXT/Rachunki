"""Nowy interfejs Rachunków (etap 1: Start i Płatności). Mały serwer HTTP nad tą samą bazą i logiką,
której używa stary panel. Słucha tylko lokalnie; z zewnątrz dostępny przez nginx i ingress Home Assistant."""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pandas as pd

from app import checklist, db, stats, subscriptions
from app.version import VERSION

PAGE = Path(__file__).parent / "static" / "index.html"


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
                                      {"sub": "sub", "per": "per"}.get(prefix, "man"))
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


def month_view(month):
    bills, subs, estimates = context()
    month = pd.Period(month, "M")
    rows = checklist.build(month, bills, subs, estimates)
    return {"month": str(month), "items": items(rows, bills), "totals": checklist.totals(rows)}


def start_view():
    bills, subs_all, estimates = context()
    today = pd.Timestamp.today()
    month = pd.Period(today, "M")
    totals = checklist.totals(checklist.build(month, bills, subs_all, estimates))
    overdue = checklist.unpaid_previous(month, bills, subs_all, estimates, start=checklist.tracking_start())

    subs = subs_all[subs_all["category"] == "sub"]
    periodic = subs_all[subs_all["category"] == "periodic"]
    media = float(sum(estimates.values()))
    fixed = media + subscriptions.summary(subs)["monthly"] \
        + subscriptions.periodic_summary(subscriptions.periodic_table(periodic))["monthly"]
    cfg = db.get_setting("fuel_period", stats.DEFAULT_FUEL_CFG)
    fuel = stats.fuel_stats(bills, *stats.fuel_window(cfg)) if not bills.empty else None

    balances, waiting, partial = [], [], 0
    if not bills.empty:
        for utility, owner in (("prad", "Enea"), ("gaz", "PGNiG")):
            hist = stats.balance_history(bills, utility)
            if not hist.empty:
                last = hist.iloc[-1]
                balances.append({"type": utility, "name": owner, "value": float(last["balance"]),
                                 "date": last["date"].date().isoformat() if pd.notna(last["date"]) else None})
        mail = bills[bills["pdf_path"].isna() & bills["source"].fillna("").str.startswith("mail-")]
        waiting = [str(x) for x in mail["invoice_no"]]
        partial = int((bills["status"] == "partial").sum())

    upcoming = [{"type": "sub", "name": r.name, "amount": float(r.amount), "date": r.date.date().isoformat(),
                 "days": (r.date - today.normalize()).days}
                for r in subscriptions.upcoming(subs_all, days=30).head(5).itertuples()]
    return {"month": str(month), "totals": totals, "savings": media, "fixed": fixed,
            "fuel": (fuel or {}).get("avg_month"), "balances": balances, "upcoming": upcoming,
            "overdue": {"count": len(overdue), "amount": float(overdue["amount"].sum()),
                        "month": None if overdue.empty else str(overdue["month"].min())},
            "waiting": waiting, "partial": partial, "version": VERSION}


def set_paid(body):
    month = str(pd.Period(body["month"], "M"))
    if body["key"] not in {i["key"] for i in month_view(month)["items"]}:
        raise ValueError("Nie ma takiej pozycji.")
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


ACTIONS = {"/api/paid": set_paid, "/api/manual": manual_add, "/api/manual-delete": manual_delete}


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, mime="application/json"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path, _, query = self.path.partition("?")
        try:
            if path.endswith("/api/start"):
                self.send(200, start_view())
            elif path.endswith("/api/month"):
                self.send(200, month_view(parse_qs(query)["m"][0]))
            elif path.endswith("/"):
                self.send(200, PAGE.read_bytes(), "text/html")
            else:
                self.send(404, {"error": "not found"})
        except (ValueError, KeyError) as e:
            self.send(400, {"error": str(e)})

    def do_POST(self):
        action = ACTIONS.get(self.path.replace("//", "/"))
        size = int(self.headers.get("Content-Length") or 0)
        # tylko JSON: zwykły formularz z obcej strony nie przejdzie
        if not action or size > 10_000 or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.send(400, {"error": "złe żądanie"})
        try:
            month = action(json.loads(self.rfile.read(size)))
        except (ValueError, KeyError, TypeError) as e:
            return self.send(400, {"error": str(e)})
        self.send(200, month_view(month))

    def log_message(self, *args):
        pass


def main():
    ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("WEB_PORT", "8600"))), Handler).serve_forever()


if __name__ == "__main__":
    main()
