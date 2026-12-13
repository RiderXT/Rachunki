"""Liczy statystyki z zapisanych danych."""
import json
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
                capital=p.get("clanCapitalContributions"), dev=total,
                behind=sum(x[2] > x[1] and x[3] > x[1] for v in cats.values() for x in v["items"]), cats=cats, war=ws.get(tag), battles=battles))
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
