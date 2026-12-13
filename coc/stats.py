"""Liczy statystyki z zapisanych danych."""
import json
from contextlib import closing
from datetime import datetime, timezone

from collector import db, get


# super jednostki bez "Super" w nazwie
SUPER = {"Sneaky Goblin", "Rocket Balloon", "Inferno Dragon", "Ice Hound"}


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
    """% rozbudowy armii: poziomy gracza / maksimum w grze (tylko wioska główna)."""
    cats = {}
    for label, key in (("Bohaterowie", "heroes"), ("Ekwipunek", "heroEquipment"),
                       ("Wojska i zwierzaki", "troops"), ("Zaklęcia", "spells")):
        items = [i for i in p.get(key, []) if i.get("village") == "home"
                 and not i.get("name", "").startswith("Super ")
                 and i.get("name") not in SUPER and not i.get("name", "").endswith(" Squad")]
        if items:
            cats[label] = {"pct": round(100 * sum(i["level"] for i in items) / sum(i["maxLevel"] for i in items)),
                           "items": [[i["name"], i["level"], i["maxLevel"]] for i in items]}
    every = [i for c in cats.values() for i in c["items"]]
    total = round(100 * sum(i[1] for i in every) / sum(i[2] for i in every)) if every else None
    return total, cats


def build(path, clan_tag, player_tag, error):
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
                "SELECT body FROM battles WHERE tag=? ORDER BY ts DESC LIMIT 20", (tag,))]
            players.append(dict(
                tag=tag, name=p.get("name"), th=p.get("townHallLevel"), role=p.get("role"),
                inClan=tag in members, trophies=p.get("trophies"), warStars=p.get("warStars"),
                donations=p.get("donations"), received=p.get("donationsReceived"),
                capital=p.get("clanCapitalContributions"), dev=total, cats=cats, war=ws.get(tag), battles=battles))
        current = None
        live = [w for w in wars if w["state"] == "inWar"]
        if live:
            w = live[-1]
            left = [[m["name"], w["attacksPerMember"] - len(m.get("attacks", []))]
                    for m in w["clan"]["members"]]
            current = dict(opponent=w["opponent"]["name"], stars=w["clan"]["stars"],
                           theirs=w["opponent"]["stars"], end=when(w.get("endTime")),
                           left=[x for x in left if x[1] > 0])
        return dict(clan=clan.get("name"), clanTag=clan_tag, me=player_tag, war=current,
                    wars=len(wars), players=players, error=error)
