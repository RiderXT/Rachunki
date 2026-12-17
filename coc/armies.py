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
from pathlib import Path

import village
from collector import db, get

G = village.G
HERO = re.compile(r"^(\d+)(?:m\d+)?(?:p(\d+))?(?:e(\d+)(?:_(\d+))?)?$")
SECTION = re.compile(r"[hiuds][0-9xmpe_-]*")
SCOPES = {"atk_me": ("me", True), "def_me": ("me", False), "atk_clan": ("clan", True), "def_clan": ("clan", False)}


# nazwy spoza gamedata.json (nowy sprzęt, którego nie ma jeszcze w bazie ClashKing)
EXTRA = {90000063: "Blizzard Axe"}


def nm(group, base, i):
    if base + int(i) in EXTRA:
        return EXTRA[base + int(i)]
    d = G[group].get(str(base + int(i)))
    if d:
        return d[0]
    return f"Nowy ekwipunek {int(i)}" if group == "e" else f"Nowa jednostka {int(i)}"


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


META = json.loads((Path(__file__).parent / "armymeta.json").read_text())   # nazwa -> [miejsce w armii, lata, maszyna]


def top_items(counter, n, k=None):
    return [[a, c, round(100 * c / n)] for a, c in counter.most_common(k)] if n else []


def avg_stars(rows):
    got = [r for r in rows if r[1] is not None]
    return round(sum(r[1] for r in got) / len(got), 2) if got else None


def archetype(a):
    """Główna jednostka (najwięcej miejsca w armii, bez maszyn) i dodatki (>=10% miejsca)."""
    use = {k: v * META.get(k, [1, 0, 0])[0] for k, v in a["u"].items() if not META.get(k, [1, 0, 0])[2]}
    if not use:
        return None, ()
    main = max(use, key=lambda k: (use[k], k))
    total = sum(use.values()) or 1
    best = sorted((k for k, v in use.items() if k != main and v >= 0.10 * total), key=lambda k: (-use[k], k))[:2]
    extra = tuple(sorted(best))          # kolejność nie ma znaczenia: ten sam zestaw to ten sam wariant
    return main, extra


def air_share(a):
    tot = fly = 0
    for k, v in a["u"].items():
        sp, flying, siege = META.get(k, [1, 0, 0])
        if not siege:
            tot += v * sp
            fly += v * sp * flying
    return fly / tot if tot else None


def army_view(code_counter, by_code):
    """Najczęstsza dokładna armia z grupy (do odtworzenia) w postaci do wyświetlenia."""
    code = code_counter.most_common(1)[0][0]
    a = by_code[code]
    sg = {k: v for k, v in a["u"].items() if META.get(k, [1, 0, 0])[2]}
    return dict(n=code_counter[code], heroes=a["h"], troops=[[k, v] for k, v in a["u"].items() if k not in sg],
                siege=list(sg.items()), spells=list(a["s"].items()), cu=list(a["cu"].items()), cs=list(a["cs"].items()))


def aggregate(entries):
    """entries: [(armia, gwiazdki, zniszczenie, kod)]"""
    n = len(entries)
    out = dict(n=n)
    if not n:
        return out
    rows = [(e[1], e[2]) for e in entries]
    out["three"] = round(100 * sum(1 for e in entries if e[1] == 3) / n)
    out["stars"] = avg_stars([(0, e[1]) for e in entries])
    got = [e[2] for e in entries if e[2] is not None]
    out["destr"] = round(sum(got) / len(got)) if got else None
    air = [x for x in (air_share(e[0]) for e in entries) if x is not None]
    out["air"] = round(100 * sum(air) / len(air)) if air else None
    by_code = {e[3]: e[0] for e in entries}
    # bohaterowie: ekwipunek pojedynczo i w parach
    hero = {}
    equip, pairs = {}, {}
    spells, cu, cs = Counter(), Counter(), Counter()
    for a, st, de, code in entries:
        for hname, pet, eq in a["h"]:
            h = hero.setdefault(hname, dict(n=0, rows=[], eq={}, pr={}, pets=Counter()))
            h["n"] += 1
            h["rows"].append((0, st))
            if pet:
                h["pets"][pet] += 1
            for x in eq:
                h["eq"].setdefault(x, []).append((0, st))
                equip.setdefault(x, []).append((0, st))
            if len(eq) == 2:
                k = tuple(sorted(eq))
                h["pr"].setdefault(k, []).append((0, st))
                pairs.setdefault((k, hname), []).append((0, st))
        spells.update(a["s"].keys())
        cu.update(a["cu"].keys())
        cs.update(a["cs"].keys())
    out["heroes"] = []
    for name, h in sorted(hero.items(), key=lambda kv: -kv[1]["n"]):
        out["heroes"].append(dict(
            name=name, n=h["n"], pct=round(100 * h["n"] / n), stars=avg_stars(h["rows"]),
            eq=[[k, len(v), round(100 * len(v) / h["n"]), avg_stars(v)] for k, v in sorted(h["eq"].items(), key=lambda kv: -len(kv[1]))[:6]],
            pairs=[[k[0], k[1], len(v), round(100 * len(v) / h["n"]), avg_stars(v)] for k, v in sorted(h["pr"].items(), key=lambda kv: -len(kv[1]))[:4]],
            pets=top_items(h["pets"], h["n"], 3)))
    out["equip"] = [[k, len(v), round(100 * len(v) / n), avg_stars(v)] for k, v in sorted(equip.items(), key=lambda kv: -len(kv[1]))[:12]]
    out["pairs"] = [[k[0][0], k[0][1], k[1], len(v), round(100 * len(v) / n), avg_stars(v)]
                    for k, v in sorted(pairs.items(), key=lambda kv: -len(kv[1]))[:10]]
    out["spells"], out["cu"], out["cs"] = top_items(spells, n, 12), top_items(cu, n, 10), top_items(cs, n, 8)
    # archetypy armii
    groups = {}
    for e in entries:
        main, extra = archetype(e[0])
        groups.setdefault(main, {}).setdefault(extra, []).append(e)
    arch, other = [], 0
    for main, vs in groups.items():
        cnt = sum(len(x) for x in vs.values())
        if main is None or cnt * 100 < n:           # poniżej 1% idzie do "innych"
            other += cnt
            continue
        allr = [e for x in vs.values() for e in x]
        variations = []
        for extra, lst in sorted(vs.items(), key=lambda kv: -len(kv[1])):
            codes = Counter(e[3] for e in lst)
            variations.append(dict(
                label=("+ " + ", ".join(extra)) if extra else "bez dodatków", extra=list(extra), n=len(lst),
                pct=round(100 * len(lst) / cnt), three=round(100 * sum(1 for e in lst if e[1] == 3) / len(lst)),
                stars=avg_stars([(0, e[1]) for e in lst]), arm=army_view(codes, by_code)))
        arch.append(dict(name=main, n=cnt, pct=round(100 * cnt / n, 1), three=round(100 * sum(1 for e in allr if e[1] == 3) / cnt),
                         stars=avg_stars([(0, e[1]) for e in allr]), var=variations[:6], more=max(len(variations) - 6, 0)))
    out["arch"] = sorted(arch, key=lambda x: -x["n"])
    out["other"] = other
    return out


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
        entries.append((decode(code), b.get("stars"), b.get("destructionPercentage"), code))
    out = aggregate(entries)
    out["without"] = without
    out["scope"], out["days"], out["kind"] = scope, days, kind
    return out
