"""Pobiera dane z API Clash of Clans i zapisuje je w SQLite. Tylko biblioteka standardowa."""
import json
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS docs (key TEXT PRIMARY KEY, fetched INTEGER, body TEXT);
CREATE TABLE IF NOT EXISTS snapshots (tag TEXT, day TEXT, body TEXT, PRIMARY KEY (tag, day));
CREATE TABLE IF NOT EXISTS wars (id TEXT PRIMARY KEY, body TEXT);
CREATE TABLE IF NOT EXISTS battles (tag TEXT, ts TEXT, body TEXT, PRIMARY KEY (tag, ts, body));
"""


def db(path):
    c = sqlite3.connect(path, timeout=30)
    c.executescript(SCHEMA)
    return c


def get(c, key):
    row = c.execute("SELECT body FROM docs WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


class Collector:
    def __init__(self, options, path):
        self.url = options["api_url"].rstrip("/")
        self.token = options["api_token"].strip()
        self.clan = options["clan_tag"].strip().upper()
        self.player = options["player_tag"].strip().upper()
        self.path = path
        self.error = ""

    def api(self, path):
        req = urllib.request.Request(self.url + path, headers={
            "Authorization": "Bearer " + self.token, "Accept": "application/json", "User-Agent": "ha-coc/0.1"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def fetch(self, c, key, path, every):
        """Zwraca dokument; pobiera go tylko, gdy jest starszy niż `every` sekund."""
        row = c.execute("SELECT fetched FROM docs WHERE key=?", (key,)).fetchone()
        if row and time.time() - row[0] < every:
            return get(c, key)
        try:
            data = self.api(path)
        except urllib.error.HTTPError as e:
            # 403 przy dzienniku wojen = dziennik prywatny, 404 = brak danych
            if e.code not in (403, 404) or key in ("clan", "p:" + self.player):
                self.error = f"{key}: HTTP {e.code}"
            return get(c, key)
        except (OSError, ValueError) as e:
            self.error = f"{key}: {e}"
            return get(c, key)
        c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), json.dumps(data)))
        c.commit()
        time.sleep(0.15)
        return data

    def save_war(self, c, war):
        if not war or war.get("state") not in ("inWar", "warEnded"):
            return
        if war.get("opponent", {}).get("tag") == self.clan:      # w CWL nasz klan bywa po prawej
            war["clan"], war["opponent"] = war["opponent"], war["clan"]
        if war.get("clan", {}).get("tag") != self.clan:
            return
        war.setdefault("attacksPerMember", 1)                    # CWL nie podaje tego pola
        key = war.get("preparationStartTime", "") + war["opponent"].get("tag", "")
        c.execute("REPLACE INTO wars VALUES (?,?)", (key, json.dumps(war)))
        c.commit()

    def run_once(self):
        self.error = ""
        q = urllib.parse.quote
        with closing(db(self.path)) as c:
            base = "/clans/" + q(self.clan)
            clan = self.fetch(c, "clan", base, 1500)
            self.save_war(c, self.fetch(c, "war", base + "/currentwar", 500))
            self.cwl(c, base)
            self.fetch(c, "warlog", base + "/warlog?limit=50", 86000)
            self.fetch(c, "raids", base + "/capitalraidseasons?limit=10", 3500)
            tags = {m["tag"] for m in (clan or {}).get("memberList", [])} | {self.player}
            day = time.strftime("%Y-%m-%d")
            for tag in sorted(tags):
                p = self.fetch(c, "p:" + tag, "/players/" + q(tag), 21000)
                if p:
                    c.execute("REPLACE INTO snapshots VALUES (?,?,?)", (tag, day, json.dumps(
                        {k: p.get(k) for k in ("trophies", "warStars", "donations", "donationsReceived",
                                               "clanCapitalContributions", "townHallLevel")})))
                log = self.fetch(c, "b:" + tag, f"/players/{q(tag)}/battlelog", 3500)
                for b in (log or {}).get("items", []):
                    c.execute("INSERT OR IGNORE INTO battles VALUES (?,?,?)",
                              (tag, str(b.get("battleTimestamp", "")), json.dumps(b, sort_keys=True)))
                c.commit()
                self.ranked(c, tag, p)
            self.fetch(c, "tiers", "/leaguetiers", 86000)

    def ranked(self, c, tag, p):
        """Historia sezonów rankingowych oraz logi ataków i obron z bieżącej i poprzedniej grupy."""
        q = urllib.parse.quote
        self.fetch(c, "lh:" + tag, f"/players/{q(tag)}/leaguehistory", 21000)
        for prefix, every in (("current", 3500), ("previous", 86000)):
            group, season = (p or {}).get(prefix + "LeagueGroupTag"), (p or {}).get(prefix + "LeagueSeasonId")
            if group and season and group != "#0":
                # klucz z numerem sezonu, więc starsze tygodnie zostają w bazie
                self.fetch(c, f"lg:{tag}:{season}", f"/leaguegroup/{q(group)}/{season}?playerTag={q(tag)}", every)

    def cwl(self, c, base):
        group = self.fetch(c, "cwl", base + "/currentwar/leaguegroup", 3500)
        if not group or group.get("state") not in ("preparation", "inWar", "warEnded"):
            return
        for rnd in group.get("rounds", []):
            for tag in rnd.get("warTags", []):
                if tag == "#0":
                    continue
                old = get(c, "cw:" + tag)
                if old and self.clan not in (old["clan"].get("tag"), old["opponent"].get("tag")):
                    continue
                every = 10 ** 9 if old and old.get("state") == "warEnded" else 500
                war = self.fetch(c, "cw:" + tag, "/clanwarleagues/wars/" + urllib.parse.quote(tag), every)
                self.save_war(c, json.loads(json.dumps(war)))

    def loop(self):
        while True:
            try:
                if self.token:
                    self.run_once()
                else:
                    self.error = "Brak klucza API w konfiguracji dodatku"
            except Exception as e:  # pętla nie może się zatrzymać
                self.error = repr(e)
            if self.error:
                print("Błąd:", self.error)
            time.sleep(300)
