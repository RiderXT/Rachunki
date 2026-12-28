"""Liczy statystyki z zapisanych danych."""
import village
import calendar
import json
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from collector import db, get


# super jednostki bez "Super" w nazwie
SUPER = {"Sneaky Goblin", "Rocket Balloon", "Inferno Dragon", "Ice Hound"}


TH = json.loads((Path(__file__).parent / "thmax.json").read_text(encoding="utf-8"))


def when(s):
    return datetime.strptime(s, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc).timestamp() if s else 0


def war_stats(wars):
    """Wydajność graczy. Pominięte ataki liczone tylko dla zakończonych wojen."""
    out = {}
    for w in wars:
        for m in w["clan"].get("members", []):
            s = out.setdefault(m["tag"], dict(wars=0, attacks=0, stars=0, destr=0, triples=0, missed=0,
                                              due=0, done=0, buckets=[0, 0, 0, 0]))
            att = m.get("attacks", [])
            s["wars"] += 1
            if w["state"] == "warEnded":
                s["due"] += w["attacksPerMember"]
                s["done"] += len(att)
                s["missed"] += max(0, w["attacksPerMember"] - len(att))
            for a in att:
                s["attacks"] += 1
                s["stars"] += a["stars"]
                s["destr"] += a["destructionPercentage"]
                s["triples"] += a["stars"] == 3
                s["buckets"][a["stars"]] += 1
    for s in out.values():
        n = s["attacks"]
        s["avg"] = round(s["stars"] / n, 2) if n else None
        s["destruction"] = round(s["destr"] / n, 1) if n else None
        s["tripleRate"] = round(100 * s["triples"] / n) if n else None
        # niezawodność: 60% średnia gwiazdek, 40% frekwencja
        s["reliability"] = round(60 * s["stars"] / n / 3 + 40 * s["done"] / s["due"]) if n and s["due"] else None
    return out


def development(p):
    """% rozbudowy: poziomy gracza / maksimum dostępne na jego ratuszu (tylko wioska główna).

    thmax.json: dla każdej nazwy wymagany ratusz kolejnych poziomów (ClashKingAssets, listopad 2026).
    Dla nazw spoza pliku zostaje maksimum z całej gry, które podaje API."""
    th = p.get("townHallLevel") or 0

    def limit(i):
        req = TH["req"].get(i["name"])
        top = sum(t <= th for t in req) if req else i["maxLevel"]
        return max(top, i["level"])          # gdy gra wyprzedzi plik

    def previous(i):
        """Maksimum z poprzedniego ratusza; poniżej niego to zaległość."""
        req = TH["req"].get(i["name"])
        return sum(t <= th - 1 for t in req) if req else 0

    def unit(i):
        name = i.get("name", "")
        return (i.get("village") == "home" and not name.startswith("Super ")
                and name not in SUPER and not name.endswith(" Squad"))

    troops = [i for i in p.get("troops", []) if unit(i)]
    groups = (("Bohaterowie", p.get("heroes", [])), ("Ekwipunek", p.get("heroEquipment", [])),
              ("Wojska", [i for i in troops if i["name"] not in TH["pets"] + TH["siege"]]),
              ("Maszyny oblężnicze", [i for i in troops if i["name"] in TH["siege"]]),
              ("Zwierzaki", [i for i in troops if i["name"] in TH["pets"]]),
              ("Zaklęcia", p.get("spells", [])))
    cats = {}
    for label, found in groups:
        # ekwipunku nie liczymy względem ratusza: maksimum z gry, bez zaległości
        gear = label == "Ekwipunek"
        items = [[i["name"], i["level"], i["maxLevel"] if gear else limit(i), 0 if gear else previous(i)]
                 for i in found if unit(i)]
        if items:
            cats[label] = {"pct": round(100 * sum(x[1] for x in items) / sum(x[2] for x in items)), "items": items}
    every = [x for label, c in cats.items() if label != "Ekwipunek" for x in c["items"]]
    total = round(100 * sum(x[1] for x in every) / sum(x[2] for x in every)) if every else None
    return total, cats


def form(items):
    """Skuteczność z listy bitew."""
    n = len(items)
    if not n:
        return {"n": 0}
    dist = [0, 0, 0, 0]
    for b in items:
        dist[b.get("stars", 0)] += 1
    return {"n": n, "avg": round(sum(b.get("stars", 0) for b in items) / n, 2),
            "destr": round(sum(b.get("destructionPercentage", 0) for b in items) / n, 1),
            "triple": round(100 * dist[3] / n), "dist": dist}


def analysis(battles, now=None):
    """Atak i obrona z całego zapisanego dziennika oraz bilans dzienny (30 dni)."""
    now = now or datetime.now(timezone.utc).timestamp()
    seen = {(b.get("battleTimestamp"), b.get("opponentPlayerTag"), b.get("attack")): b for b in battles}
    items = [(when(b.get("battleTimestamp")), b) for b in seen.values()]

    def side(attack, days=None, kind=None):
        return form([b for t, b in items if bool(b.get("attack")) == attack
                     and (days is None or t >= now - days * 86400)
                     and (kind is None or b.get("battleType") == kind)])

    out = {}
    for name, attack in (("atk", True), ("def", False)):
        out[name] = {"all": side(attack), "d7": side(attack, 7), "d30": side(attack, 30),
                     "ranked": side(attack, kind="ranked"), "normal": side(attack, kind="homeVillage")}
    daily = {}
    for t, b in items:
        if t >= now - 30 * 86400:
            daily.setdefault(b["battleTimestamp"][:8], []).append(b)
    out["daily"] = []
    for day in sorted(daily):
        atk = form([b for b in daily[day] if b.get("attack")])
        out["daily"].append([day, atk["n"], len(daily[day]) - atk["n"], atk.get("avg"), atk.get("destr")])
    first = min((t for t, _ in items if t), default=None)
    out["since"] = first
    return out


def war_log(wars, tag, now=None):
    """Wojny gracza (najnowsze na górze) i forma z 30/60/90 dni."""
    now = now or datetime.now(timezone.utc).timestamp()
    rows = []
    for w in wars:
        for m in w["clan"].get("members", []):
            if m["tag"] == tag:
                att = m.get("attacks", [])
                rows.append({"end": when(w.get("endTime")), "opponent": w["opponent"].get("name"),
                             "attacks": [[a["stars"], a["destructionPercentage"]] for a in att],
                             "missed": max(0, w["attacksPerMember"] - len(att)) if w["state"] == "warEnded" else 0})
    rows.sort(key=lambda r: r["end"], reverse=True)
    windows = []
    for days in (30, 60, 90):
        att = [{"stars": s, "destructionPercentage": d}
               for r in rows if r["end"] >= now - days * 86400 for s, d in r["attacks"]]
        windows.append([days, form(att)])
    return rows[:40], windows


# strona pokazuje tylko te pola bitwy; reszta (łupy, kody armii) zostaje w bazie
SHOWN = ("attack", "battleType", "stars", "destructionPercentage", "battleTimestamp",
         "opponentName", "opponentTownHallLevel")


def build(path, clan_tag, player_tag, error, status=None):
    with closing(db(path)) as c:
        clan = get(c, "clan") or {}
        wars = [json.loads(r[0]) for r in c.execute("SELECT body FROM wars ORDER BY id")]
        ws = war_stats(wars)
        members = {m["tag"]: m for m in clan.get("memberList", [])}
        players = []
        for tag in sorted(set(members) | {player_tag}):
            p = get(c, "p:" + tag)
            if not p:
                continue
            total, cats = development(p)
            battles = [json.loads(r[0]) for r in c.execute(
                "SELECT body FROM battles WHERE tag=? ORDER BY ts DESC LIMIT 30", (tag,))]
            every = [json.loads(r[0]) for r in c.execute("SELECT body FROM battles WHERE tag=?", (tag,))]
            history = [[day, json.loads(body).get("trophies")] for day, body in c.execute(
                "SELECT day, body FROM snapshots WHERE tag=? ORDER BY day DESC LIMIT 30", (tag,))][::-1]
            tiers = {t["id"]: t for t in (get(c, "tiers") or {}).get("items", [])}
            icon = lambda t: (t.get("iconUrls") or {}).get("large") or (t.get("iconUrls") or {}).get("small")
            seasons = [dict(s, tier=tiers.get(s.get("leagueTierId"), {}).get("name"),
                            icon=icon(tiers.get(s.get("leagueTierId"), {})))
                       for s in (get(c, "lh:" + tag) or {}).get("items", [])]
            groups = {k.rsplit(":", 1)[1]: json.loads(body) for k, body in c.execute(
                "SELECT key, body FROM docs WHERE key LIKE ?", (f"lg:{tag}:%",))}
            warlog, warform = war_log(wars, tag)
            current = groups.get(str(p.get("currentLeagueSeasonId"))) or {}
            table = sorted(current.get("members", []), key=lambda m: -m.get("leagueTrophies", 0))
            rank = next((i + 1 for i, m in enumerate(table) if m.get("playerTag") == tag), None)
            week = dict(season=p.get("currentLeagueSeasonId"), rank=rank, size=len(table),
                        trophies=table[rank - 1].get("leagueTrophies") if rank else None)
            # z grup zostają tylko logi gracza; lista 100 uczestników jest za duża na odpowiedź
            logs = {k: {"atk": v.get("attackLogs", []), "def": v.get("defenseLogs", [])} for k, v in groups.items()}
            squads = [[i["name"], i["level"], i["maxLevel"]] for i in p.get("troops", [])
                      if i.get("name", "").endswith(" Squad")]
            legend = p.get("legendStatistics") or {}
            owner = p.get("clan") or {}
            card = dict(exp=p.get("expLevel"), clan=owner.get("name"),
                        badge=(owner.get("badgeUrls") or {}).get("medium"),
                        league=(p.get("leagueTier") or {}).get("name"),
                        leagueId=(p.get("leagueTier") or {}).get("id"),
                        leagueIcon=((p.get("leagueTier") or {}).get("iconUrls") or {}).get("large")
                        or ((p.get("leagueTier") or {}).get("iconUrls") or {}).get("small"),
                        bestTrophies=p.get("bestTrophies"), legendTrophies=legend.get("legendTrophies"),
                        bestRank=(legend.get("bestSeason") or {}).get("rank"))
            players.append(dict(
                card=card, squads=squads,
                seasons=seasons, groups=logs, week=week, warlog=warlog, warform=warform,
                stats=analysis(every), history=history,
                tag=tag, name=p.get("name"), th=p.get("townHallLevel"), role=p.get("role"),
                inClan=tag in members, trophies=p.get("trophies"), warStars=p.get("warStars"),
                donations=p.get("donations"), received=p.get("donationsReceived"),
                capital=p.get("clanCapitalContributions"), dev=total,
                behind=sum(x[2] > x[1] and x[3] > x[1] for v in cats.values() for x in v["items"]), cats=cats, war=ws.get(tag), battles=[{k: b.get(k) for k in SHOWN} for b in battles if b.get("battleType") == "ranked"][:30]))
        current = None
        wdoc = get(c, "war") or {}
        live = [w for w in wars if w["state"] == "inWar"]
        if not live and wdoc.get("state") == "preparation" and (wdoc.get("clan") or {}).get("tag") == clan_tag:
            current = dict(state="prep", opponent=wdoc["opponent"]["name"], start=when(wdoc.get("startTime")),
                           prep=when(wdoc.get("preparationStartTime")), end=when(wdoc.get("endTime")),
                           size=wdoc.get("teamSize"),
                           badge=(wdoc["clan"].get("badgeUrls") or {}).get("medium"),
                           theirBadge=(wdoc["opponent"].get("badgeUrls") or {}).get("medium"))
        if live:
            w = live[-1]
            per = w["attacksPerMember"]
            left = [[m["name"], per - len(m.get("attacks", []))] for m in w["clan"]["members"]]
            used = sum(len(m.get("attacks", [])) for m in w["clan"]["members"])
            current = dict(opponent=w["opponent"]["name"], stars=w["clan"]["stars"],
                           theirs=w["opponent"]["stars"], end=when(w.get("endTime")),
                           start=when(w.get("startTime")), prep=when(w.get("preparationStartTime")),
                           used=used, total=per * len(w["clan"]["members"]),
                           destr=w["clan"].get("destructionPercentage"),
                           theirDestr=w["opponent"].get("destructionPercentage"),
                           left=[x for x in left if x[1] > 0],
                           badge=(w["clan"].get("badgeUrls") or {}).get("medium"),
                           theirBadge=(w["opponent"].get("badgeUrls") or {}).get("medium"),
                           members=[dict(name=m["name"], left=per - len(m.get("attacks", [])),
                                         att=[[x["stars"], x["destructionPercentage"]] for x in m.get("attacks", [])])
                                    for m in sorted(w["clan"]["members"], key=lambda m: m.get("mapPosition", 0))])
        history = []
        for w in wars:                       # własne zapisy są świeższe niż dziennik z API
            if w["state"] != "warEnded" or w.get("attacksPerMember") != 2 or (w.get("clan") or {}).get("tag") != clan_tag:
                continue
            a, b = w["clan"], w["opponent"]
            res = "win" if (a["stars"], a.get("destructionPercentage", 0)) > (b["stars"], b.get("destructionPercentage", 0)) \
                else "lose" if (a["stars"], a.get("destructionPercentage", 0)) < (b["stars"], b.get("destructionPercentage", 0)) else "tie"
            ths = sorted(m.get("townhallLevel") or 0 for m in b.get("members", []) if m.get("townhallLevel"))
            history.append(dict(end=when(w.get("endTime")), result=res, opponent=b.get("name"),
                                badge=(b.get("badgeUrls") or {}).get("small"), stars=a["stars"], theirs=b["stars"],
                                destr=a.get("destructionPercentage"), theirDestr=b.get("destructionPercentage"),
                                size=w.get("teamSize"), oppTh=ths[len(ths) // 2] if ths else None,
                                mine=next((len(m.get("attacks") or []) for m in a.get("members", [])
                                           if m.get("tag") == player_tag), 0)))
        cwl_hist = []
        for w in wars:                       # wojny CWL: jeden atak na gracza, zapisywane przez collector
            if w["state"] != "warEnded" or w.get("attacksPerMember") == 2 or (w.get("clan") or {}).get("tag") != clan_tag:
                continue
            a, b = w["clan"], w["opponent"]
            res = "win" if (a["stars"], a.get("destructionPercentage", 0)) > (b["stars"], b.get("destructionPercentage", 0)) \
                else "lose" if (a["stars"], a.get("destructionPercentage", 0)) < (b["stars"], b.get("destructionPercentage", 0)) else "tie"
            me_m = next((m for m in a.get("members", []) if m.get("tag") == player_tag), None)
            cwl_hist.append(dict(end=when(w.get("endTime")), prep=when(w.get("preparationStartTime")), result=res,
                                 opponent=b.get("name"), badge=(b.get("badgeUrls") or {}).get("small"),
                                 stars=a["stars"], theirs=b["stars"], destr=a.get("destructionPercentage"),
                                 theirDestr=b.get("destructionPercentage"), size=w.get("teamSize"),
                                 mine=len((me_m or {}).get("attacks") or []) if me_m else None,
                                 myStars=sum(x.get("stars", 0) for x in (me_m or {}).get("attacks") or []) if me_m else None))
        cwl_hist.sort(key=lambda h: -(h["end"] or 0))
        for w in (get(c, "warlog") or {}).get("items", []):
            o = w.get("opponent") or {}
            if not o.get("name"):
                continue                      # wpisy ligi wojennej nie mają przeciwnika
            k = w.get("clan") or {}
            if any(abs((when(w.get("endTime")) or 0) - (h["end"] or 0)) < 3600 for h in history):
                continue
            history.append(dict(end=when(w.get("endTime")), result=w.get("result"), opponent=o.get("name"),
                                badge=(o.get("badgeUrls") or {}).get("small"), stars=k.get("stars"),
                                theirs=o.get("stars"), destr=k.get("destructionPercentage"),
                                theirDestr=o.get("destructionPercentage"), size=w.get("teamSize")))
        raw_village = get(c, "village:" + player_tag.lstrip("#").upper())
        settings = get(c, "settings") or {}
        over = {k[5:]: json.loads(b) for k, b in c.execute("SELECT key, body FROM docs WHERE key LIKE 'wiki:%'")}
        from collector import boost_for
        bb_, rb_ = boost_for(settings, player_tag)       # Gold Pass osobno dla każdego konta, kończy się z miesiącem
        village_data = village.analyze(raw_village, builder=bb_, research=rb_, over=over) if raw_village else None
        history.sort(key=lambda h: -(h["end"] or 0))
        ts = lambda k: (c.execute("SELECT fetched FROM docs WHERE key=?", (k,)).fetchone() or [None])[0]
        me = player_tag
        accts = list(settings.get("accounts") or [])
        if not any(x["tag"] == player_tag for x in accts):
            pd = get(c, "p:" + player_tag) or {}
            accts.insert(0, dict(tag=player_tag, name=pd.get("name") or player_tag, th=pd.get("townHallLevel")))
        def tsx(x):
            try:
                return calendar.timegm(time.strptime(x[:15], "%Y%m%dT%H%M%S"))
            except (TypeError, ValueError):
                return None
        gp, rd, cg = get(c, "gp") or {}, ((get(c, "raids") or {}).get("items") or [None])[0] or {}, get(c, "cwl") or {}
        events = dict(gp=dict(s=tsx(gp.get("startTime")), e=tsx(gp.get("endTime"))) if gp.get("endTime") else None,
                      raid=dict(state=rd.get("state"), s=tsx(rd.get("startTime")), e=tsx(rd.get("endTime"))) if rd.get("endTime") else None,
                      cwl=cg.get("state"))
        fresh = dict(clan=ts("clan"), war=ts("war"), warlog=ts("warlog"), raids=ts("raids"), player=ts("p:" + me),
                     battles=ts("b:" + me), ranking=ts("lh:" + me), village=ts("village:" + me.lstrip("#").upper()),
                     )
        return dict(clan=clan.get("name"), clanTag=clan_tag, fresh=fresh, status=status or {}, me=player_tag, war=current, history=history[:20], cwlHistory=cwl_hist[:40], village=village_data,
                    wiki=get(c, "wikistatus"), events=events,
                    settings=dict(clan_tag=clan_tag, player_tag=player_tag, builder_boost=bb_,
                                  research_boost=rb_, notify=settings.get("notify") or {},
                                  accounts=accts),
                    wars=len(wars), players=players, error=error)
