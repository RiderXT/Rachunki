"""Składy armii z dziennika bitew (armyShareCode): jakich bohaterów, ekwipunku i jednostek używa się najczęściej.

Format kodu (jak w linku "CopyArmy"): sekcje zaczynają się literą
  h  bohaterowie, rozdzieleni "-":  <nr>[m<n>][p<zwierzak>][e<sprzęt>[_<sprzęt>]]
  u  wojska "<ilość>x<id>-...", s  czary, i  wojska w zamku klanu, d  czary w zamku klanu
Numery to przesunięcia względem identyfikatorów w grze (wojska 4000000, czary 26000000,
bohaterowie 28000000, zwierzaki 73000000, ekwipunek 90000000)."""
import json
import re
import time
from collections import Counter
from contextlib import closing

import village
from collector import db, get

G = village.G
HERO = re.compile(r"^(\d+)(?:m\d+)?(?:p(\d+))?(?:e(\d+)(?:_(\d+))?)?$")
SECTION = re.compile(r"[hiuds][0-9xmpe_-]*")
SCOPES = {"atk_me": ("me", True), "def_me": ("me", False), "atk_clan": ("clan", True), "def_clan": ("clan", False)}


def nm(group, base, i):
    d = G[group].get(str(base + int(i)))
    return d[0] if d else f"#{base + int(i)}"


def pairs(text, group, base):
    out = {}
    for part in text.split("-"):
        qty, _, ident = part.partition("x")
        if qty.isdigit() and ident.isdigit() and int(qty) > 0:
            out[nm(group, base, ident)] = out.get(nm(group, base, ident), 0) + int(qty)
    return out


def decode(code):
    """Kod armii -> {h: [[bohater, zwierzak|None, [sprzęt]]], u, s, cu, cs: {nazwa: ilość}}."""
    code = (code or "").split("army=")[-1]
    out = dict(h=[], u={}, s={}, cu={}, cs={})
    for sec in SECTION.findall(code):
        kind, body = sec[0], sec[1:]
        if kind == "h":
            for entry in body.split("-"):
                m = HERO.match(entry)
                if not m:
                    continue
                eq = [nm("e", 90000000, x) for x in m.groups()[2:] if x]
                out["h"].append([nm("h", 28000000, m.group(1)), nm("p", 73000000, m.group(2)) if m.group(2) else None, eq])
        elif kind == "u":
            out["u"] = pairs(body, "u", 4000000)
        elif kind == "s":
            out["s"] = pairs(body, "s", 26000000)
        elif kind == "i":
            out["cu"] = pairs(body, "u", 4000000)
        elif kind == "d":
            out["cs"] = pairs(body, "s", 26000000)
    return out


def ts_of(b):
    try:
        return time.mktime(time.strptime(b["battleTimestamp"][:15], "%Y%m%dT%H%M%S")) - time.timezone
    except Exception:
        return 0


def ranked(counter, total, top=None):
    rows = [[k, v, round(100 * v / total)] for k, v in counter.most_common(top)] if total else []
    return rows


def aggregate(entries):
    """entries: [(armia, gwiazdki, zniszczenie)]"""
    n = len(entries)
    heroes, equip, pets = Counter(), Counter(), Counter()
    hero_eq = {}
    troops, spells, cu, cs = Counter(), Counter(), Counter(), Counter()
    qty = {}
    combos = {}
    stars = destr = scored = 0
    for a, st, de in entries:
        for hname, pet, eq in a["h"]:
            heroes[hname] += 1
            hero_eq.setdefault(hname, Counter()).update(eq)
            equip.update(eq)
            if pet:
                pets[pet] += 1
        for src, dst in ((a["u"], troops), (a["s"], spells), (a["cu"], cu), (a["cs"], cs)):
            dst.update(src.keys())
        for src, tag in ((a["u"], "u"), (a["s"], "s"), (a["cu"], "cu"), (a["cs"], "cs")):
            for k, v in src.items():
                qty.setdefault((tag, k), []).append(v)
        key = (tuple(sorted(h[0] for h in a["h"])), tuple(sorted(a["u"])), tuple(sorted(a["s"])))
        c = combos.setdefault(key, dict(n=0, stars=0, destr=0, sc=0, arm=[]))
        c["n"] += 1
        c["arm"].append(a)
        if st is not None:
            c["stars"] += st
            c["destr"] += de or 0
            c["sc"] += 1
            stars += st
            destr += de or 0
            scored += 1
    avg = lambda tag, k: round(sum(qty[(tag, k)]) / len(qty[(tag, k)]), 1)
    top = []
    for c in sorted(combos.values(), key=lambda c: -c["n"])[:6]:
        arms = c["arm"]
        h_eq = {}
        for a in arms:
            for hname, pet, eq in a["h"]:
                h_eq.setdefault(hname, [Counter(), Counter()])[0].update(eq)
                if pet:
                    h_eq[hname][1][pet] += 1
        top.append(dict(
            n=c["n"], pct=round(100 * c["n"] / n), stars=round(c["stars"] / c["sc"], 2) if c["sc"] else None,
            destr=round(c["destr"] / c["sc"]) if c["sc"] else None,
            heroes=[[k, [e for e, _ in v[0].most_common(2)], v[1].most_common(1)[0][0] if v[1] else None]
                    for k, v in sorted(h_eq.items())],
            troops=[[k, round(sum(a["u"].get(k, 0) for a in arms) / len(arms))] for k in sorted(arms[0]["u"])],
            spells=[[k, round(sum(a["s"].get(k, 0) for a in arms) / len(arms))] for k in sorted(arms[0]["s"])],
            cu=[[k, round(sum(a["cu"].get(k, 0) for a in arms) / len(arms))] for k in sorted({x for a in arms for x in a["cu"]})],
            cs=[[k, round(sum(a["cs"].get(k, 0) for a in arms) / len(arms))] for k in sorted({x for a in arms for x in a["cs"]})]))
    return dict(
        n=n, stars=round(stars / scored, 2) if scored else None, destr=round(destr / scored) if scored else None,
        heroes=[[k, v, round(100 * v / n), [[e, c] for e, c in hero_eq[k].most_common(3)]] for k, v in heroes.most_common()] if n else [],
        equip=ranked(equip, n, 16), pets=ranked(pets, n),
        troops=[[k, v, round(100 * v / n), avg("u", k)] for k, v in troops.most_common(24)] if n else [],
        spells=[[k, v, round(100 * v / n), avg("s", k)] for k, v in spells.most_common(12)] if n else [],
        cu=[[k, v, round(100 * v / n), avg("cu", k)] for k, v in cu.most_common(8)] if n else [],
        cs=[[k, v, round(100 * v / n), avg("cs", k)] for k, v in cs.most_common(8)] if n else [],
        combos=top)


def build(path, me, scope="atk_me", days=30, kind="all"):
    who, attack = SCOPES.get(scope, SCOPES["atk_me"])
    since = time.time() - days * 86400 if days else 0
    with closing(db(path)) as c:
        clan = get(c, "clan") or {}
        tags = {me} if who == "me" else {m["tag"] for m in clan.get("memberList", [])} | {me}
        rows = c.execute("SELECT tag, body FROM battles").fetchall()
    entries, without, seen = [], 0, set()
    for tag, body in rows:
        if tag not in tags:
            continue
        b = json.loads(body)
        if bool(b.get("attack")) != attack or ts_of(b) < since:
            continue
        if kind == "ranked" and b.get("battleType") not in ("ranked", "legend"):
            continue
        code = b.get("armyShareCode")
        if not code:
            without += 1
            continue
        # ta sama bitwa u dwóch śledzonych graczy (atakujący i broniący) liczy się raz
        key = (code, b.get("battleTimestamp"), b.get("stars"), b.get("destructionPercentage"))
        if key in seen:
            continue
        seen.add(key)
        entries.append((decode(code), b.get("stars"), b.get("destructionPercentage")))
    out = aggregate(entries)
    out["without"] = without
    out["scope"], out["days"], out["kind"] = scope, days, kind
    return out
