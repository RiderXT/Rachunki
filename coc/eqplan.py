"""Plan wymian Wydobywcy (Prospector) liczony na serwerze - port logiki z index.html (eqEff / eqSim / eqProsp).
Dzięki temu powiadomienie o wymianie opiera się na najnowszych danych (wojny, nowy eksport), nawet gdy strona jest zamknięta."""
import copy
import datetime
import math
import zoneinfo

INF = math.inf
EQD = dict(ore=[0, 0, 0], ts=0, sb=dict(on=1, th=0, days=7),
           war=dict(on=1, dr=0.75, auto=1, n=9, th=0, wars=12, w=7, d=1, l=1, att=2),
           cwl=dict(on=1, th=0, won=4, draw=0), tr=dict(on=1, n=[0, 0, 2], free=0), pr=dict(on=1),
           rs=21600, tw=0, dn=[], q=[])
EQSB = {8: [480, 33, 1], 9: [630, 42, 1], 10: [760, 43, 1], 11: [860, 47, 1], 12: [950, 51, 1], 13: [1050, 56, 1], 14: [1100, 60, 1],
        15: [1200, 66, 2], 16: [1300, 69, 2], 17: [1400, 78, 2], 18: [1500, 81, 2], 19: [1600, 87, 3]}
EQWR = {8: [380, 15, 0], 9: [410, 18, 0], 10: [460, 21, 3], 11: [560, 24, 3], 12: [610, 27, 4], 13: [710, 30, 4], 14: [810, 33, 4],
        15: [960, 36, 5], 16: [1110, 39, 6], 17: [1110, 39, 6], 18: [1110, 39, 6], 19: [1110, 39, 6]}
EQTR = [[500, 350], [50, 300], [5, 350]]
EQU = [2000, 120, 2]
EQGL = {3: 20, 6: 100, 9: 200, 12: 400, 15: 600, 18: 600, 21: 600, 24: 600, 27: 600, 30: 750, 33: 800}
EQST = {9: 10, 12: 20, 15: 30, 18: 50, 21: 100, 24: 120, 27: 150, 30: 130, 33: 145}
EQGLL = {3: 20, 6: 50, 9: 100, 12: 250, 15: 450, 18: 600, 21: 650, 24: 700, 27: 730, 30: 760, 33: 790}
EQSTL = {9: 10, 12: 15, 15: 30, 18: 50, 21: 90, 24: 110, 27: 125, 30: 135, 33: 140}
TZ = zoneinfo.ZoneInfo("Europe/Warsaw")


def merge(d, s):
    if isinstance(d, dict) and isinstance(s, dict):
        o = {k: merge(v, s[k]) if k in s else copy.deepcopy(v) for k, v in d.items()}
        for k, v in s.items():
            if k not in o:
                o[k] = v
        return o
    return d if s is None else s


def eq_th(x, t):
    return max(8, min(19, x or t or 18))


def sh(l):
    if l < 2:
        return 0
    if l <= 9:
        return [0, 0, 120, 240, 400, 600, 840, 1120, 1440, 1800][l]
    return 1900 + 100 * (l - 10) if l <= 27 else 3700 + 100 * (l - 28)


def cost(l, mx):
    if mx > 27:
        return [sh(l), EQGLL.get(l, 0), EQSTL.get(l, 0)]
    return [sh(l), EQGL.get(l, 0), (EQST.get(l, 0) if mx > 18 else 0)]


def war_p(E, now, hist):
    H = [h for h in hist if h.get("end") and h.get("result") in ("win", "lose", "tie")]
    if not E["auto"] or not H:
        return dict(th=E["th"], wars=E["wars"], w=E["w"], d=E["d"], l=E["l"])
    L = H[:E["n"]]
    ths = sorted(h["oppTh"] for h in L if h.get("oppTh"))
    return dict(th=E["th"] or (ths[len(ths) >> 1] if ths else 0), wars=len([h for h in H if h["end"] > now - 30 * 86400]),
                w=len([h for h in L if h["result"] == "win"]), d=len([h for h in L if h["result"] == "tie"]),
                l=len([h for h in L if h["result"] == "lose"]))


def inc(EQ, th, now, hist):
    z = [0, 0, 0]

    def tz(x):
        return eq_th(x, th)
    sb = [x * EQ["sb"]["days"] / 7 * 30 for x in EQSB[tz(EQ["sb"]["th"])]] if EQ["sb"]["on"] else z
    P = war_p(EQ["war"], now, hist)
    n = max(1, P["w"] + P["d"] + P["l"])
    wf = (P["w"] + P["d"] * EQ["war"]["dr"] + P["l"] / 2) / n
    war = [P["wars"] * EQ["war"]["att"] * x * wf for x in EQWR[tz(P["th"])]] if EQ["war"]["on"] else z
    lost = max(0, 7 - EQ["cwl"]["won"] - EQ["cwl"]["draw"])
    cwl = [x * (EQ["cwl"]["won"] + EQ["cwl"]["draw"] * EQ["war"]["dr"] + lost / 2) for x in EQWR[tz(EQ["cwl"]["th"])]] if EQ["cwl"]["on"] else z
    tr = [EQTR[o][0] * EQ["tr"]["n"][o] * 30 / 7 + (10 * 30 / 7 if o == 1 and EQ["tr"]["free"] else 0) for o in range(3)] if EQ["tr"]["on"] else z
    mo = [sb[o] + war[o] + cwl[o] + tr[o] for o in range(3)]
    return dict(sb=sb, tr=tr, day=[x / 30 for x in mo], P=P)


def eff(EQ, I, now, th, hist, cwl_hist):
    ts = EQ["ts"]
    k = lambda t: math.floor((t - EQ["rs"]) / 86400)
    nr = max(0, k(now) - k(ts)) if ts else 0
    wk = max(0, math.floor((now - EQ["tw"]) / 604800) - math.floor((ts - EQ["tw"]) / 604800)) if ts else 0
    we = [0, 0, 0]
    if EQ["war"]["on"] and ts:
        a = EQWR.get(eq_th(I["P"]["th"], th), [0, 0, 0])
        for h in list(hist) + list(cwl_hist):
            if not h.get("end") or h["end"] <= ts or h["end"] > now or h.get("result") not in ("win", "lose", "tie"):
                continue
            n = h["mine"] if h.get("mine") is not None else EQ["war"]["att"]
            f = 1 if h["result"] == "win" else EQ["war"]["dr"] if h["result"] == "tie" else 0.5
            for o in range(3):
                we[o] += a[o] * n * f
    return [max(0, (x or 0) + I["sb"][o] / 30 * nr + I["tr"][o] * 7 / 30 * wk + we[o]) for o, x in enumerate(EQ["ore"])]


def sim(items, ore0, rate, convs):
    ts = tp = 0
    spent = [0, 0, 0]
    jump = [0, 0, 0]
    inf = False
    ci = 0
    steps = []
    applied = []

    def bal(t):
        return [ore0[o] + rate[o] * t - spent[o] + jump[o] for o in range(3)]
    for ii, it in enumerate(items):
        for l in range(it["f"] + 1, it["t"] + 1):
            c = cost(l, it["mx"])
            t = 0
            if inf:
                steps.append((ii, INF))
                continue
            while True:
                se = convs[ci]["t"] if ci < len(convs) else INF
                tt = ts
                bad = False
                for o in range(3):
                    need = c[o] + spent[o] - ore0[o] - jump[o]
                    if need <= rate[o] * tt + 1e-9:
                        continue
                    if rate[o] <= 0:
                        bad = True
                        break
                    to = need / rate[o]
                    if to > tt:
                        tt = to
                if not bad and tt <= se:
                    t = tt
                    break
                if bad and se == INF:
                    inf = True
                    break
                cv = convs[ci]
                ci += 1
                bb = bal(cv["t"])
                if bb[cv["f"]] >= cv["a"] - 1e-9:
                    jump[cv["f"]] -= cv["a"]
                    jump[cv["to"]] += cv["b"]
                    applied.append(cv)
                ts = max(ts, cv["t"])
            if inf:
                steps.append((ii, INF))
                continue
            spent = [spent[o] + c[o] for o in range(3)]
            steps.append((ii, t))
            tp = t
            ts = t
    return dict(steps=steps, end=tp, inf=inf, applied=applied)


def fin(r, n):
    out = []
    for i in range(n):
        st = [t for ii, t in r["steps"] if ii == i]
        out.append(st[-1] if st else 0)
    return out


def better(a, b):
    for x, y in zip(a, b):
        if x < y - 0.02:
            return True
        if x > y + 0.02:
            return False
    return False


def prosp(items, ore0, rate, base, s0, lock=None):
    convs = []
    if base["inf"] or base["end"] <= 0:
        return convs
    max_d = math.ceil(base["end"]) + 1
    fn = fin(base, len(items))
    d0 = 1 if s0 else 0
    if lock and not s0:      # wymiana na dziś już ogłoszona w powiadomieniu - zostaje na dziś bez zmian
        c0 = [dict(t=0, f=lock["f"], to=lock["g"], a=EQU[lock["f"]], b=EQU[lock["g"]])]
        r0 = sim(items, ore0, rate, c0)
        if not r0["inf"] and any(x["t"] == 0 for x in r0["applied"]):
            convs, fn, d0 = c0, fin(r0, len(items)), 1
    for d in range(d0, max_d):
        best = None
        bf = fn
        for f in range(3):
            for g in range(3):
                if f == g:
                    continue
                cand = convs + [dict(t=d, f=f, to=g, a=EQU[f], b=EQU[g])]
                r = sim(items, ore0, rate, cand)
                if r["inf"] or not any(x["t"] == d for x in r["applied"]):
                    continue
                rf = fin(r, len(items))
                if better(rf, bf):
                    bf = rf
                    best = cand
        if best:
            convs = best
            fn = bf
    return convs


def day_key(t):
    d = datetime.datetime.fromtimestamp(t, TZ)
    return f"{d.year}-{d.month - 1}-{d.day}"


def plan(eqp, data, now):
    """eqp: słownik stanu ekwipunku z widoku; data: wynik stats.build (history, cwlHistory, village.eq/th). Zwraca {'at','c'} jak eqnext."""
    EQ = merge(EQD, eqp or {})
    if not EQ["pr"]["on"] or not EQ["ts"]:
        return dict(at=int(now), c=[])
    v = data.get("village") or {}
    th = v.get("th") or 18
    byn = {e[0]: e for e in (v.get("eq") or [])}
    items = []
    for x in EQ["q"]:
        e = byn.get(x.get("n"))
        if not e:
            continue
        mx, cur = e[3], e[2]
        if cur >= (min(x["to"], mx) if x.get("to") is not None else mx):
            continue
        f = max(1, min(mx - 1, max(cur, x["fo"] if x.get("fo") is not None else 0)))
        t = max(f + 1, min(mx, x["to"] if x.get("to") is not None else mx))
        items.append(dict(name=x["n"], mx=mx, f=f, t=t))
    if not items:
        return dict(at=int(now), c=[])
    hist, ch = data.get("history") or [], data.get("cwlHistory") or []
    I = inc(EQ, th, now, hist)
    ore = eff(EQ, I, now, th, hist, ch)
    base = sim(items, ore, I["day"], [])
    s0 = any(x.get("k") == day_key(now) for x in EQ["dn"])
    lk = (eqp or {}).get("_lock")
    lk = lk if lk and lk.get("k") == day_key(now) else None
    convs = prosp(items, ore, I["day"], base, s0, lk)
    return dict(at=int(now), c=[dict(d=x["t"], f=x["f"], g=x["to"], a=x["a"], b=x["b"]) for x in convs])
