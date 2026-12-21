"""Dobór najtańszego koszyka: ile paczek którego wariantu kupić, żeby wyszła potrzebna ilość karmy."""
from math import ceil, gcd
from functools import reduce


def per_kg(price, grams):
    return price / (grams / 1000) if grams else None


def best_basket(packs, target_g, over=0.25, ship_cost=0.0, free_from=None):
    """Najtańsza kombinacja paczek o łącznej wadze od target_g do target_g*(1+over).

    packs: lista słowników {id, name, grams, price}; grams to waga całej paczki.
    Zwraca {items, grams, cost, shipping, total, per_kg, over_g} albo None, gdy się nie da.
    Koszt dostawy jest doliczany, gdy wartość towaru jest poniżej progu darmowej dostawy
    (dla każdej wagi liczona jest kombinacja o najniższej cenie towaru).
    """
    packs = [p for p in packs if p.get("grams") and p.get("price") and p["price"] > 0]
    if not packs or target_g <= 0:
        return None
    unit = reduce(gcd, [int(p["grams"]) for p in packs] + [int(target_g)])
    unit = max(unit, 50)                                   # nie schodzimy poniżej 50 g na krok
    lo = ceil(target_g / unit)
    hi = max(lo, int(target_g * (1 + over) // unit))
    sizes = [max(1, round(p["grams"] / unit)) for p in packs]
    inf = float("inf")
    cost = [inf] * (hi + 1)
    pick = [None] * (hi + 1)
    cost[0] = 0.0
    for a in range(1, hi + 1):
        for i, size in enumerate(sizes):
            if a >= size and cost[a - size] + packs[i]["price"] < cost[a] - 1e-9:
                cost[a] = cost[a - size] + packs[i]["price"]
                pick[a] = i
    best = None
    for a in range(lo, hi + 1):
        if cost[a] == inf:
            continue
        ship = 0.0 if (free_from is not None and cost[a] >= free_from) else float(ship_cost or 0)
        total = cost[a] + ship
        if best is None or total < best[0] - 1e-9:
            best = (total, a, ship)
    if best is None:
        return None
    total, a, ship = best
    counts = {}
    left = a
    while left > 0:
        i = pick[left]
        counts[i] = counts.get(i, 0) + 1
        left -= sizes[i]
    items = [{"id": packs[i]["id"], "name": packs[i]["name"], "count": n, "grams": packs[i]["grams"],
              "price": packs[i]["price"]} for i, n in sorted(counts.items())]
    grams = sum(it["count"] * it["grams"] for it in items)
    goods = round(cost[a], 2)
    return {"items": items, "grams": grams, "cost": goods, "shipping": round(ship, 2),
            "total": round(goods + ship, 2), "per_kg": round((goods + ship) / (grams / 1000), 2),
            "over_g": grams - int(target_g)}
