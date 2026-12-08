"""Import pliku CSV wyeksportowanego z Drivvo (sekcje ##Vehicle, ##Refuelling, ##Expense, ##Service)."""
import csv
import io


def sections(text):
    out, name = {}, None
    for row in csv.reader(io.StringIO(text.lstrip("﻿"))):
        if not row or not any(row):
            continue
        if row[0].startswith("##"):
            name = row[0][2:]
            out[name] = []
        elif name:
            out[name].append(row)
    return {k: (v[0], v[1:]) for k, v in out.items() if v}


def num(v):
    try:
        return float(v.replace(",", "."))
    except ValueError:
        return 0.0


def parse(text):
    """Zwraca (ustawienia auta, lista wpisów)."""
    data = sections(text)
    if "Refuelling" not in data:
        raise ValueError("To nie wygląda na plik CSV z Drivvo (brak sekcji tankowań).")
    vehicle = {}
    if data.get("Vehicle", (None, []))[1]:
        row = data["Vehicle"][1][0]
        vehicle = {"vehicle": row[0][:40]}
        if num(row[3]) > 0:
            vehicle["tank"] = num(row[3])

    entries, fills = [], []
    for row in data["Refuelling"][1]:
        # kolumny: 0 licznik, 1 data; paliwa po 5 kolumn od 2, 7 i 12; 17 spalanie; 22 stacja
        used = [i for i, col in enumerate((2, 7, 12)) if row[col] and num(row[col + 3]) > 0]
        consumption = [num(x) for x in row[17].split(";")]
        for i in used:
            col = (2, 7, 12)[i]
            fills.append({"kind": "fuel", "date": row[1][:16].replace(" ", "T"), "odometer": int(num(row[0])),
                          "liters": round(num(row[col + 3]), 3), "total": round(num(row[col + 2]), 2),
                          "fuel": row[col][:20], "full": int(row[col + 4] == "Tak"), "note": row[22][:100],
                          "missed": 0, "_cons": consumption[min(i, len(consumption) - 1)]})
    fills.sort(key=lambda f: f["date"])
    # Drivvo nie eksportuje znacznika "zapomniałem poprzedniego". Gdy pełny bak nie ma tam wyliczonego
    # spalania, mimo że są późniejsze tankowania, następne tankowanie oznaczamy jako przerwę.
    for fuel in {f["fuel"] for f in fills}:
        same = [f for f in fills if f["fuel"] == fuel]
        for prev, nxt in zip(same, same[1:]):
            if prev["full"] and not prev["_cons"]:
                nxt["missed"] = 1
    entries += [{k: v for k, v in f.items() if k != "_cons"} for f in fills]

    for name, title_col in (("Expense", (3, 8)), ("Service", (3, 4))):
        for row in data.get(name, (None, []))[1]:
            note = " · ".join(row[i] for i in title_col if row[i])[:100]
            entries.append({"kind": name.lower(), "date": row[1][:16].replace(" ", "T"),
                            "odometer": int(num(row[0])) or None, "liters": None, "total": round(num(row[2]), 2),
                            "fuel": None, "full": None, "note": note, "missed": 0})
    return vehicle, entries
