"""Statystyki wioski z eksportu JSON z gry (budynki, pułapki, wojska itd.) względem maksimum dla ratusza."""
import json
import time
from pathlib import Path

G = json.loads((Path(__file__).parent / "gamedata.json").read_text())
SC = json.loads((Path(__file__).parent / "supercharge.json").read_text())
HOME = {"Defense": "Obrona", "Army": "Armia", "Resource": "Zasoby", "Wall": "Mury", "Worker": "Obrona",
        "Worker2": "Baza budowniczego", "Helper": "Pomocnicy"}
RES = {"Gold": "Złoto", "Elixir": "Eliksir", "Dark Elixir": "Mroczny eliksir", "Gems": "Klejnoty",
       "Builder Gold": "Złoto BB", "Builder Elixir": "Eliksir BB"}
RESEARCH = {"Wojska", "Maszyny oblężnicze", "Zaklęcia", "Zwierzaki"}
ZONES = [("Struktury", ["Obrona", "Armia", "Zasoby", "Pozostałe budynki", "Pułapki"], "builder"),
         ("Supercharge", ["Supercharge"], "builder"), ("Crafted Def.", ["Crafted Defense"], "builder"),
         ("Strażnicy", ["Strażnicy"], "builder"), ("Mury", ["Mury"], "builder"),
         ("Laboratorium", ["Wojska", "Maszyny oblężnicze", "Zaklęcia"], "research"),
         ("Bohaterowie", ["Bohaterowie"], "hero"), ("Ekwipunek", ["Ekwipunek"], "none"),
         ("Zwierzaki", ["Zwierzaki"], "research")]
ORDER = ["Obrona", "Armia", "Zasoby", "Mury", "Pozostałe budynki", "Pułapki", "Supercharge", "Crafted Defense", "Bohaterowie", "Wojska",
         "Maszyny oblężnicze", "Zaklęcia", "Zwierzaki", "Strażnicy", "Pomocnicy", "Ekwipunek", "Baza budowniczego"]


def cap(req, th):
    """Najwyższy poziom dostępny na danym ratuszu (0 = pozycja jeszcze niedostępna)."""
    return sum(1 for r in req if r <= th)


def tail(spec, cur, mx, timer):
    """Koszt i czas, które zostały do poziomu mx; trwające ulepszenie liczone od pozostałego czasu."""
    _, _, _, res, req, cost, tm = spec
    c = sum(cost[cur - 1:mx - 1])
    t = sum(tm[cur - 1:mx - 1])
    if timer and cur - 1 < len(tm):
        t -= tm[cur - 1]                         # trwające ulepszenie: czas liczony osobno (pozostały)
        c -= cost[cur - 1]                       # trwające ulepszenie jest już opłacone
    return res, c, t


HELP_BOOST = 3600     # jedno okno pracy pomocnika trwa 1 h
HELP_PERIOD = 86400   # pomocnika przypisuje się raz na dobę


def helped(t0, e, h0, c0, m, rec):
    """Ile zostało do końca po e sekundach od eksportu, gdy pomocnik (poziom m) przyspiesza:
    w oknie pracy czas płynie (1 + m) razy szybciej. h0 - ile sekund okna zostało w chwili eksportu,
    c0 - za ile zaczyna się następne okno, rec - czy pomocnik przypisuje się sam."""
    def prog(x):
        p = x + m * min(x, max(h0, 0))
        if rec:
            k = 0
            while c0 + k * HELP_PERIOD < x:
                s = c0 + k * HELP_PERIOD
                p += m * (min(x, s + HELP_BOOST) - s)
                k += 1
        return p
    lo, hi = e, e + t0 + 1
    now_left = max(0, t0 - prog(e))
    for _ in range(50):                            # kiedy postęp dojdzie do t0
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if prog(mid) < t0 else (lo, mid)
    nxt = None
    if rec:
        k = 0
        while c0 + k * HELP_PERIOD < e:
            k += 1
        nxt = c0 + k * HELP_PERIOD - e
    # oszczędzony czas: okno widoczne w eksporcie liczy się w całości (jak w grze), kolejne okna - zgodnie z upływem
    saved = m * (HELP_BOOST - h0 + min(e, h0)) if h0 > 0 else 0
    if rec:
        k = 0
        while c0 + k * HELP_PERIOD < e:
            s = c0 + k * HELP_PERIOD
            saved += m * (min(e, s + HELP_BOOST) - s)
            k += 1
    return int(now_left), int(hi - e), (int(nxt) if nxt is not None and nxt < now_left else None), int(saved)


def analyze(raw, now=None, builder=0, research=0, over=None):
    """over: nadpisania z wiki {id budynku: {req, cost, time, sc}} - mają pierwszeństwo przed bazą ClashKing."""
    over = over or {}

    def spec_of(group, key):
        spec = G[group].get(key)
        if spec and group == "b" and key in over:
            o = over[key]
            spec = spec[:4] + [o["req"], o["cost"], o["time"]]
        return spec

    now = now or time.time()
    ts = raw.get("timestamp") or now
    items = {k: [] for k in ORDER}
    th = max((b.get("lvl", 0) for b in raw.get("buildings", []) if b.get("data") == 1000001), default=0)
    bh = max((b.get("lvl", 0) for b in raw.get("buildings2", []) if b.get("data") == 1000034), default=0)
    busy = []
    finished = []      # ulepszenia, które skończyły się od chwili eksportu: [nazwa, kategoria, czas zakończenia]
    assign = []        # ulepszenia, do których przypisano pomocnika (helper_recurrent / helper_timer)

    hinfo = {k: (h.get("lvl", 0), h.get("helper_cooldown") or 0) for h in raw.get("helpers", [])
             for k in [{93000000: "builder", 93000001: "lab"}.get(h.get("data"))] if k}

    def add(cat, group, rows, limit, label=None):
        for r in rows:
            spec = spec_of(group, str(r.get("data")))
            if not spec or "lvl" not in r:
                continue
            mx = cap(spec[4], limit)
            if not mx:
                continue
            cur, cnt, timer = r["lvl"], r.get("cnt", 1), r.get("timer") or 0
            name = spec[0]
            ended = False
            assigned = (r.get("helper_timer") or 0) > 0 or (bool(r.get("helper_recurrent")) and "helper_timer" not in r)
            hx = None                                  # [do końca z pomocnikiem, za ile następne skrócenie]
            if timer:                                  # czas płynie od chwili eksportu
                hi = hinfo.get("lab" if cat in RESEARCH else "builder")
                if assigned and hi and cat != "Zwierzaki":
                    timer, fin, nxt, sav = helped(timer, now - ts, r.get("helper_timer") or 0, hi[1], hi[0],
                                             bool(r.get("helper_recurrent")))
                    hx = [fin, nxt, sav, hi[0]]
                else:
                    timer = int(timer - (now - ts))
                if timer <= 0:                         # ulepszenie już się skończyło
                    cur, timer, ended = cur + 1, 0, True
                    finished.append([spec[0], cat, int(ts + (r.get("timer") or 0))])
            res, c, t = tail(spec, min(cur, mx), mx, timer)
            steps = []                                 # kolejne poziomy jednej sztuki: [poziom docelowy, koszt, czas, trwa]
            for lv in range(min(cur, mx), mx):
                if lv - 1 < len(spec[6]):
                    run = bool(timer) and lv == cur
                    steps.append([lv + 1, 0 if run else spec[5][lv - 1], timer if run else spec[6][lv - 1], int(run)])
            items[cat].append(dict(name=name, lvl=cur, max=mx, cnt=cnt, res=res, cost=c * cnt, time=t * cnt,
                                   timer=timer, rem=timer * cnt, chain=t, bb=spec[1] != "home", steps=steps,
                                   pmax=min(cap(spec[4], limit - 1), mx),
                                   paid=sum(spec[5][:max(min(cur, mx) - 1, 0)]) * cnt, totc=sum(spec[5][:mx - 1]) * cnt))
            # Przypisany pomocnik: znacznik helper_recurrent bez pola helper_timer (Minion Prince, Sky Wagon) albo
            # helper_timer > 0. Wpis z helper_timer = 0 (Longshot) nie jest przypisaniem - potwierdzone przez gracza.
            if assigned and timer:
                assign.append([cat, name])
            if timer or ended:                         # skończone od eksportu zostaje na liście jako "gotowe"
                bst = research if cat in RESEARCH else builder
                lv0 = cur - 1 if ended else cur            # poziom sprzed tego ulepszenia
                total = int(spec[6][lv0 - 1] * (1 - bst / 100)) if 0 < lv0 <= len(spec[6]) else 0
                busy.append([name, lv0 + 1, timer, cat, 1 if assigned else 0, total, hx])

    for r in raw.get("buildings", []):
        spec = G["b"].get(str(r.get("data")))
        if not spec or spec[1] != "home" or r.get("data") == 1000001:   # sam Ratusz nie jest "do dokończenia"
            continue
        add(HOME.get(spec[2], "Pozostałe budynki"), "b", [r], th)
    add("Pułapki", "t", raw.get("traps", []), th)
    # Supercharge: poziom zapisany przy wpisie budynku (brak klucza = 0), dotyczy wszystkich sztuk we wpisie
    for r in raw.get("buildings", []):
        key = str(r.get("data"))
        spec = SC["sc"].get(key)
        if key in over and over[key].get("sc"):             # Supercharge z wiki (wyłącza też ręczne "off")
            spec = dict(spec or {}, name=G["b"][key][0], res=G["b"][key][3], **over[key]["sc"])
            spec.pop("off", None)
        if not spec or spec.get("off") or spec["req"] > th:
            continue
        bspec = spec_of("b", key)
        if bspec and r.get("lvl", 0) < cap(bspec[4], th):    # Supercharge tylko dla budynku na maksymalnym poziomie
            continue
        lv, cnt, n = r.get("supercharge", 0), r.get("cnt", 1), len(spec["lv"])
        rest = spec["lv"][lv:]
        items["Supercharge"].append(dict(name=spec["name"], lvl=lv, max=n, cnt=cnt, res=spec["res"],
                                         cost=sum(c for c, _ in rest) * cnt, time=sum(t for _, t in rest) * cnt,
                                         timer=0, chain=sum(t for _, t in rest), bb=False,
                                         steps=[[lv + i + 1, c, t, 0] for i, (c, t) in enumerate(rest)]))
    # Crafted Defense: moduły obrony ze Stacji Rzemieślniczej
    mods = {m["id"]: m for m in SC["cr"]}
    for b in raw.get("buildings", []):
        for ty in b.get("types", []):
            for mo in ty.get("modules", []):
                m = mods.get(mo.get("data"))
                if not m:
                    continue
                mx, lv = cap(m["req"], th), mo.get("lvl", 1)
                if not mx:
                    continue
                items["Crafted Defense"].append(dict(
                    name=m["name"], lvl=lv, max=mx, cnt=1, res=m["res"], cost=sum(m["cost"][lv:mx]),
                    time=sum(m["time"][lv:mx]), timer=0, chain=sum(m["time"][lv:mx]), bb=False,
                    steps=[[i + 1, m["cost"][i], m["time"][i], 0] for i in range(lv, mx)]))
    add("Bohaterowie", "h", raw.get("heroes", []), th)
    add("Maszyny oblężnicze", "u", raw.get("siege_machines", []), th)
    units = [u for u in raw.get("units", []) if G["u"].get(str(u["data"]), ["", "", ""])[2] != "Workshop"]
    add("Wojska", "u", units, th)
    add("Zaklęcia", "s", raw.get("spells", []), th)
    add("Zwierzaki", "p", raw.get("pets", []), th)
    add("Strażnicy", "g", raw.get("guardians", []), th)
    add("Pomocnicy", "hp", raw.get("helpers", []), th)
    add("Baza budowniczego", "b", raw.get("buildings2", []), bh)
    add("Baza budowniczego", "t", raw.get("traps2", []), bh)
    add("Baza budowniczego", "h", raw.get("heroes2", []), bh)
    add("Baza budowniczego", "u", raw.get("units2", []), bh)
    # ekwipunek: bez limitu ratusza (zgodnie z ustaleniem), tylko postęp do najwyższego poziomu
    eqrows = []
    for r in raw.get("equipment", []):
        spec = G["e"].get(str(r.get("data")))
        if spec:
            eqrows.append([spec[0], spec[1], r["lvl"], max(spec[2], r["lvl"])])
            items["Ekwipunek"].append(dict(name=spec[0], lvl=r["lvl"], max=max(spec[2], r["lvl"]), cnt=1,
                                           res="", cost=0, time=0, timer=0, bb=False, pmax=0))
    cats = []
    for name in ORDER:
        rows = items[name]
        if not rows:
            continue
        # jedna pozycja na nazwę: poziomy z liczbą sztuk
        boost = research if name in RESEARCH else builder
        byname = {}
        for r in rows:
            e = byname.setdefault(r["name"], dict(name=r["name"], max=r["max"], lv=[], timer=0, cost={}, secs=0, n=0, chain=0,
                                                  res=RES.get(r["res"], r["res"]), steps=[], low=10 ** 9))
            e["lv"].append([r["lvl"], r["cnt"]])
            if r["lvl"] < e["max"]:
                e["n"] += r["cnt"]
            if r.get("steps") and r["lvl"] < e["low"]:     # rozpiska poziomów dla najniższej sztuki
                e["low"] = r["lvl"]
                e["steps"] = [[a, int(b * (1 - boost / 100)), g if f else int(g * (1 - boost / 100)), f]
                              for a, b, g, f in r["steps"]]
            e["timer"] = max(e["timer"], r["timer"])
            e["chain"] = max(e["chain"], int(r.get("chain", 0) * (1 - boost / 100) + r.get("rem", 0) / max(r["cnt"], 1)))
            if r["cost"]:
                k = RES.get(r["res"], r["res"])
                e["cost"][k] = e["cost"].get(k, 0) + int(r["cost"] * (1 - boost / 100))
            e["secs"] += int(r["time"] * (1 - boost / 100)) + r.get("rem", 0)
        for e in byname.values():
            e["lv"].sort(reverse=True)
            e["done"] = all(l >= e["max"] for l, _ in e["lv"])
            e.pop("low", None)
        cur = sum(min(r["lvl"], r["max"]) * r["cnt"] for r in rows)
        top = sum(r["max"] * r["cnt"] for r in rows)
        topT = sum((r["max"] - r.get("pmax", 0)) * r["cnt"] for r in rows)
        curT = sum(max(0, min(r["lvl"], r["max"]) - r.get("pmax", 0)) * r["cnt"] for r in rows)
        pctT = round(100 * curT / topT, 1) if topT else 100
        paidC, totC = sum(r.get("paid", 0) for r in rows), sum(r.get("totc", 0) for r in rows)
        cost = {}
        for r in rows:
            if r["cost"]:
                k = RES.get(r["res"], r["res"])
                cost[k] = cost.get(k, 0) + r["cost"]
        cost = {k: int(v * (1 - boost / 100)) for k, v in cost.items()}
        secs = int(sum(r["time"] for r in rows) * (1 - boost / 100) + sum(r.get("rem", 0) for r in rows))
        chain = int(max((r.get("chain", 0) * (1 - boost / 100) + r.get("rem", 0) / max(r["cnt"], 1) for r in rows),
                        default=0))
        slots = sum(r["cnt"] for r in rows if r["time"] > 0 or r.get("rem", 0) > 0)
        cats.append(dict(name=name, pct=(round(100 * paidC / totC, 1) if totC else pctT), pctT=pctT, byCost=bool(totC), paidC=paidC, totC=totC, pctAll=round(100 * cur / top, 1) if top else 100, curT=curT, topT=topT, cost=cost, cur=cur, top=top, chain=chain,
                         cnt=sum(r["cnt"] for r in rows), maxed=sum(r["cnt"] for r in rows if r["lvl"] >= r["max"]),
                         secs=secs, slots=slots, days=round(secs / 86400, 1),
                         items=sorted(byname.values(), key=lambda e: (e["done"], e["name"]))))
    home = [c for c in cats if c["name"] not in ("Baza budowniczego", "Ekwipunek", "Pomocnicy")]
    total = {}
    for c in home:
        if c["name"] == "Mury":          # mury można ulepszać za złoto albo eliksir - nie liczą się do łącznych wydatków
            continue
        for k, v in c["cost"].items():
            total[k] = total.get(k, 0) + v
    hrows = [r for n in ORDER if n not in ("Baza budowniczego", "Ekwipunek", "Pomocnicy") for r in items[n]]
    cur = sum(min(r["lvl"], r["max"]) * r["cnt"] for r in hrows)
    top = sum(r["max"] * r["cnt"] for r in hrows)
    coll = {k: [len(raw.get(r, [])), G["tot"][t]] for k, r, t in
            (("Dekoracje", "decos", "decorations"), ("Scenerie", "sceneries", "sceneries"),
             ("Skórki", "skins", "skins"), ("Elementy domu stolicy", "house_parts", "capital_house_parts"),
             ("Emotki", "emotes", "emotes"))}
    # postęp ważony kosztem (jak paski stref), bez murów; sama liczba poziomów zawyżała wynik (98% tuż po awansie ratusza)
    pc = sum(c["paidC"] for c in home if c["name"] != "Mury")
    tc = sum(c["totC"] for c in home if c["name"] != "Mury")
    hpct = round(100 * pc / tc, 1) if tc else (round(100 * cur / top, 1) if top else 0)
    huts = sum(b.get("cnt", 1) for b in raw.get("buildings", []) if b.get("data") in (1000015, 1000064))
    ctypes = sum(len(b.get("types", [])) for b in raw.get("buildings", []))
    for c in cats:        # ilu budowniczych może pracować naraz: tyle, ile jest pozycji do ulepszenia
        if c["name"] in RESEARCH or c["name"] in ("Ekwipunek", "Pomocnicy"):
            c["par"] = 1
        elif c["name"] == "Crafted Defense":
            c["par"] = max(1, min(huts, ctypes or 3))
        else:
            c["par"] = max(1, min(huts, c["slots"]))
        c["tpar"] = int(max(c["secs"] / c["par"], c["chain"]))
    lab_n = max(1, sum(1 for b in busy if b[3] in RESEARCH and b[3] != "Zwierzaki" and b[2] > 0))   # goblin w laboratorium = 2 badania naraz
    by = {c["name"]: c for c in cats}
    zones = []
    for zname, members, kind in ZONES:
        part = [by[m] for m in members if m in by]
        if not part:
            continue
        cost = {}
        for c in part:
            for k, v in c["cost"].items():
                cost[k] = cost.get(k, 0) + v
        cur, top = sum(c["cur"] for c in part), sum(c["top"] for c in part)
        secs = sum(c["secs"] for c in part)
        if zname == "Laboratorium":
            par = lab_n
        elif kind == "research" or kind == "none":
            par = 1
        elif zname == "Crafted Def.":
            par = part[0]["par"]
        else:
            par = min(huts, sum(c["slots"] for c in part))
        chain = max(c["chain"] for c in part)
        cand = [(e["chain"], e["name"]) for c in part for e in c["items"] if not e["done"] and e["chain"]]
        crit = dict(zip(("chain", "name"), max(cand))) if cand else None
        curT, topT = sum(c["curT"] for c in part), sum(c["topT"] for c in part)
        paidC, totC = sum(c["paidC"] for c in part), sum(c["totC"] for c in part)
        zones.append(dict(name=zname, kind=kind, chain=chain, pct=(round(100 * paidC / totC, 1) if totC else (round(100 * curT / topT, 1) if topT else 100)),
                          pctT=round(100 * curT / topT, 1) if topT else 100, byCost=bool(totC),
                          pctAll=round(100 * cur / top, 1) if top else 100, curT=curT, topT=topT,
                          cnt=sum(c["cnt"] for c in part), maxed=sum(c["maxed"] for c in part), cost=cost, secs=secs,
                          par=max(par, 1), crit=crit, tpar=int(max(secs / max(par, 1), chain))))
    builder_secs = sum(z["secs"] for z in zones if z["kind"] == "builder")
    helpers = {}
    for h in raw.get("helpers", []):
        key = {93000000: "builder", 93000001: "lab"}.get(h.get("data"))
        if key:
            cd = max(0, int((h.get("helper_cooldown") or 0) - (now - ts)))
            target = next((n for c, n in assign if c != "Zwierzaki" and (c in RESEARCH) == (key == "lab")), None)
            helpers[key] = dict(lvl=h.get("lvl", 0), cooldown=cd, target=target)
    nth = None
    spec = G["b"].get("1000001")
    if spec and th - 1 < len(spec[5]):
        trow = next((b for b in raw.get("buildings", []) if b.get("data") == 1000001), {})
        trem = max(0, int((trow.get("timer") or 0) - (now - ts)))
        nth = dict(lvl=th + 1, res=RES.get(spec[3], spec[3]), cost=int(spec[5][th - 1] * (1 - builder / 100)),
                   secs=int(spec[6][th - 1] * (1 - builder / 100)), rem=trem)
    plan = []        # do planera: [kategoria, nazwa, zasób, poziom, ile sztuk, [[poziom docelowy, koszt, czas], ...]]
    for n in ORDER:
        if n in ("Mury", "Pomocnicy", "Ekwipunek", "Baza budowniczego"):
            continue
        bst = research if n in RESEARCH else builder
        for r in sorted(items[n], key=lambda x: (x["name"], x["lvl"])):
            if not r.get("steps") or r["lvl"] >= r["max"]:
                continue
            st = [[a_, int(b_ * (1 - bst / 100)), int(g_ * (1 - bst / 100))] for a_, b_, g_, f_ in r["steps"] if not f_ and g_ > 0]
            if st:
                plan.append([n, r["name"], RES.get(r["res"], r["res"]), r["lvl"], r["cnt"], st, int(r.get("timer") or 0)])
    return dict(labSlots=lab_n, th=th, bh=bh, nextTh=nth, helpers=helpers, eq=eqrows, builders=max(huts, 1), zones=zones, builderSecs=builder_secs,
                labSecs=sum(z["secs"] for z in zones if z["name"] == "Laboratorium"),
                petSecs=sum(z["secs"] for z in zones if z["name"] == "Zwierzaki"),
                boost=dict(builder=builder, research=research), ts=ts, pct=hpct, cost=total,
                days=round(sum(c["secs"] for c in home) / 86400, 1), cats=cats, collection=coll,
                busy=sorted(busy, key=lambda b: b[2]), plan=plan, finished=finished, boosts=raw.get("boosts", {}))
