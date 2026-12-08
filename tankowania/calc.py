"""Wyliczenia: spalanie między tankowaniami do pełna, koszty, miesiące."""
from datetime import date

KEYS = ("odometer", "liters", "total")


def _day(e):
    return date.fromisoformat(e["date"][:10])


def segments(fills):
    """Odcinki od pełnego do pełnego baku, osobno dla każdego paliwa:
    (id zaczynającego, id kończącego, km, litry, paliwo). Odcinek z pominiętym tankowaniem odpada."""
    out = []
    for fuel in sorted({f.get("fuel") or "" for f in fills}):
        start, liters = None, 0.0
        for f in (x for x in fills if (x.get("fuel") or "") == fuel):
            if f.get("missed"):
                start = None
            if start is not None:
                liters += f["liters"]
            if f["full"]:
                if start is not None and f["odometer"] > start["odometer"]:
                    out.append((start["id"], f["id"], f["odometer"] - start["odometer"], liters, fuel))
                start, liters = f, 0.0
    return out


def _consumption(segs):
    km = sum(s[2] for s in segs)
    return sum(s[3] for s in segs) / km * 100 if km else None


def _ratio(a, b):
    return a / b if b else None


def report(entries, tank=50.0, main="LPG", start=None, end=None, today=None):
    """Koszty i litry obejmują wszystkie paliwa; spalanie, ceny i prognozy tankowania tylko paliwo `main`."""
    entries = sorted(entries, key=lambda e: (e["date"], e["id"]))
    # Odcinki spalania liczone są z całej historii; do okresu należą te, które się w nim kończą.
    segs = segments([e for e in entries if e["kind"] == "fuel" and e.get("fuel") == main])
    first = entries[0]["date"][:10] if entries else None
    before_odo = max((e["odometer"] for e in entries if start and e["date"][:10] < start and e["odometer"]), default=None)
    history = entries
    entries = [e for e in entries if (not start or e["date"][:10] >= start) and (not end or e["date"][:10] <= end)]
    chosen = {e["id"] for e in entries}
    segs = [s for s in segs if s[1] in chosen]
    fills = [e for e in entries if e["kind"] == "fuel" and e.get("fuel") == main]
    every = [e for e in entries if e["kind"] == "fuel"]
    by_start = {s[0]: s[3] / s[2] * 100 for s in segs}
    for e in entries:
        e["consumption"] = by_start.get(e["id"])
        e["price"] = _ratio(e["total"], e["liters"]) if e["kind"] == "fuel" else None

    def span(items):
        days = (_day(items[-1]) - _day(items[0])).days + 1 if items else 0
        odo = [e["odometer"] for e in items if e["odometer"]]
        if start or end:
            # wybrany okres liczy się w całości, ale nie przed pierwszym wpisem i nie w przyszłość
            now = (today or date.today()).isoformat()
            since, until = max(start or first or now, first or now), min(end or now, now)
            days = max((date.fromisoformat(until) - date.fromisoformat(since)).days + 1, 0) if items else 0
        if before_odo is not None and odo:
            odo = odo + [before_odo]
        return days, (max(odo) - min(odo) if odo else 0)

    days, km = span(entries)
    fdays, fkm = span(every)
    mkm = span(fills)[1]
    cost = sum(e["total"] for e in entries)
    fcost = sum(e["total"] for e in every)
    liters = sum(e["liters"] for e in every)
    main_cost = sum(e["total"] for e in fills)
    main_liters = sum(e["liters"] for e in fills)
    by_fuel = [{"fuel": name, "cost": sum(e["total"] for e in every if e["fuel"] == name),
                "liters": sum(e["liters"] for e in every if e["fuel"] == name)}
               for name in sorted({e["fuel"] for e in every}, key=lambda f: (f != main, f))]
    cons = _consumption(segs)
    prices = [e["price"] for e in fills if e["price"]]
    visits = len(fills)
    gaps = visits - 1

    months = []
    for key in sorted({e["date"][:7] for e in entries}):
        items = [e for e in entries if e["date"][:7] == key]
        ids = {e["id"] for e in items}
        mf = [e for e in fills if e["id"] in ids]
        before = [e["odometer"] for e in history if e["date"][:7] < key and e["odometer"]]
        odo = [e["odometer"] for e in items if e["odometer"]]
        months.append({
            "month": key, "cost": sum(e["total"] for e in items),
            "fuel": sum(e["total"] for e in items if e["kind"] == "fuel"),
            "km": max(odo) - (max(before) if before else min(odo)) if odo else 0,
            # odcinek należy do miesiąca tankowania, które go zamyka
            "consumption": _consumption([s for s in segs if s[1] in ids]),
            "price": _ratio(sum(e["total"] for e in mf), sum(e["liters"] for e in mf)),
        })

    gap_days = ((_day(fills[-1]) - _day(fills[0])).days / gaps) if gaps > 0 else None
    next_fill = None
    full_at = next((i for i in range(len(fills) - 1, -1, -1) if fills[i]["full"]), None)
    if full_at is not None and cons and gap_days:
        # od ostatniego pełnego baku; dolewki po nim wydłużają zasięg
        since = fills[full_at:]
        next_fill = {"odometer": round(since[0]["odometer"] + sum(f["liters"] for f in since) / cons * 100),
                     "date": date.fromordinal(_day(fills[-1]).toordinal() + round(gap_days)).isoformat()}
    return {
        "entries": entries[::-1], "months": months[::-1],
        "odometer": max((e["odometer"] for e in entries if e["odometer"]), default=0),
        "next": next_fill,
        "general": {"cost": cost, "per_day": _ratio(cost, days), "per_km": _ratio(cost, km), "km": km,
                    "km_day": _ratio(km, days), "count": len(entries)},
        "fuel": {"count": visits, "full": sum(1 for f in fills if f["full"]),
                 "cost": fcost, "per_day": _ratio(fcost, fdays), "per_km": _ratio(fcost, fkm),
                 "liters": liters, "per_fill": _ratio(main_liters, visits), "liters_day": _ratio(liters, fdays),
                 "price": _ratio(main_cost, main_liters), "by_fuel": by_fuel, "price_min": min(prices, default=None),
                 "price_max": max(prices, default=None), "consumption": cons,
                 "cons_min": min(by_start.values(), default=None), "cons_max": max(by_start.values(), default=None),
                 "km_between": _ratio(mkm, gaps) if gaps > 0 else None, "days_between": gap_days,
                 "range": tank / cons * 100 if cons else None,
                 "month_forecast": fcost / fdays * 30 if fdays > 1 else None},
    }
