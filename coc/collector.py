"""Pobiera dane z API Clash of Clans i zapisuje je w SQLite. Tylko biblioteka standardowa."""
import json
import village
import wiki
import sqlite3
import calendar
import os
import threading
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


def put(c, key, obj):
    c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), json.dumps(obj)))
    c.commit()


def boost_for(settings, tag):
    """Gold Pass (budowniczowie, badania) dla konta; wygasa z końcem miesiąca. Stare, wspólne ustawienie dotyczy pierwszego konta."""
    tag = (tag or "").upper()
    b = (settings.get("boosts") or {}).get(tag)
    if b is None:
        accts = settings.get("accounts") or []
        first = (accts[0]["tag"] if accts else settings.get("player_tag") or "").upper()
        if tag != first:
            return 0, 0
        b = dict(builder=settings.get("builder_boost", 0), research=settings.get("research_boost", 0), month=settings.get("boost_month"))
    if b.get("month") not in (None, time.strftime("%Y-%m")):
        return 0, 0
    return b.get("builder", 0) or 0, b.get("research", 0) or 0


def get(c, key):
    row = c.execute("SELECT body FROM docs WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def ui_key(opt, tag):
    """Stan widoku: pierwsze konto (z konfiguracji dodatku) ma klucz 'ui', kolejne 'ui:<TAG>'."""
    tag = tag.strip().upper()
    return "ui" if tag == opt.strip().upper() else "ui:" + tag


class Collector:
    def __init__(self, options, path):
        self.url = options["api_url"].rstrip("/")
        self.token = options["api_token"].strip()
        self.opt_clan = options["clan_tag"].strip().upper()
        self.opt_player = options["player_tag"].strip().upper()
        self.clan, self.player = self.opt_clan, self.opt_player
        self.path = path
        self.error = ""
        self.wake = threading.Event()
        self.wiki_force = False
        self.pending = False      # żądanie odświeżenia z przycisku
        self.force = False        # odświeżenie na żądanie: ignoruje wiek zapisanych danych
        self.last_run = 0
        self.last_force = 0

    def apply_settings(self, c):
        """Tagi z ustawień na stronie mają pierwszeństwo przed tymi z konfiguracji dodatku."""
        s = get(c, "settings") or {}
        if "boost_month" not in s and (s.get("builder_boost") or s.get("research_boost")):
            s["boost_month"] = time.strftime("%Y-%m")             # bonus Gold Pass wygasa z końcem miesiąca
            c.execute("REPLACE INTO docs VALUES (?,?,?)", ("settings", int(time.time()), json.dumps(s)))
            c.commit()
        self.clan = (s.get("clan_tag") or self.opt_clan).strip().upper()
        self.player = (s.get("player_tag") or self.opt_player).strip().upper()
        return s

    def get_settings(self, c):
        return get(c, "settings") or {}

    def ha(self, method, path, body=None):
        req = urllib.request.Request("http://supervisor/core/api" + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + os.environ.get("SUPERVISOR_TOKEN", ""),
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)

    def notify_services(self):
        try:
            return sorted(f"notify.{n}" for d in self.ha("GET", "/services") if d["domain"] == "notify"
                          for n in d["services"])
        except Exception:
            return []

    def send(self, service, title, message):
        domain, _, name = service.partition(".")
        self.ha("POST", f"/services/{domain}/{name}", {"title": title, "message": message,
                                                     "data": {"url": "/dashboard-coc/coc", "clickAction": "/dashboard-coc/coc"}})

    def acct_sfx(self, tag):
        return "" if tag.upper() == self.opt_player else ":" + tag.upper()

    def notify_helpers(self, c, n, tag, pre):
        """Pomocnik jest wolny: ulepszenie, do którego był przypisany, już się skończyło i minął cooldown."""
        raw = get(c, "village:" + tag.lstrip("#").upper())
        if not raw:
            return
        info = village.analyze(raw).get("helpers", {})
        names = {"builder": "Pomocnik budowniczego", "lab": "Pomocnik laboratorium"}
        for kind, h in info.items():
            if h["target"] or h["cooldown"] > 0:
                continue
            key = f"notified:helper:{kind}:{raw.get('timestamp')}"
            if get(c, key):
                continue
            self.send(n["service"], "Clash of Clans",
                      pre + f"{names[kind]} jest nieprzypisany i gotowy do pracy. Przypisz go do kolejnego ulepszenia.")
            c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), "true"))
            c.commit()

    def refresh_eqplan(self, c):
        """Co cykl przelicza plan wymian rudy z najnowszych danych (stan z widoku + wojny + eksport wioski) i zapisuje jako eqsrv."""
        import stats
        import eqplan
        c.commit()
        key = ui_key(self.opt_player, self.player)
        ui = get(c, key) or {}
        try:
            eqp = json.loads(ui.get("eqp") or "null")
        except ValueError:
            return
        if not eqp or not (eqp.get("pr") or {"on": 1}).get("on", 1):
            return
        now = int(time.time())
        data = stats.build(self.path, self.clan, self.player, self.error)
        try:
            lk = json.loads(ui.get("eqlock") or "null")
        except ValueError:
            lk = None
        new = eqplan.plan(dict(eqp, _lock=lk), data, now)
        try:
            old = json.loads(ui.get("eqsrv") or "null")
        except ValueError:
            old = None
        if old and old.get("c") == new["c"] and now - old.get("at", 0) < 6 * 3600 \
                and eqplan.day_key(old.get("at", 0)) == eqplan.day_key(now):
            return
        ui["eqsrv"] = json.dumps(new)
        c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), json.dumps(ui)))
        c.commit()

    def notify_prospector(self, c, n, tag, pre):
        """Wydobywca: w chwili resetu pomocników (stała godzina, domyślnie 06:00 UTC) wysyła, jaką rudę wymienić dziś.
        Plan wymian liczy strona (zapisuje go w stanie widoku jako eqnext); dzień 0 to bieżący dzień gry, dzień k to k-ty reset po zapisaniu planu."""
        ui = get(c, ui_key(self.opt_player, tag)) or {}
        try:
            nx = json.loads(ui.get("eqsrv") or ui.get("eqnext") or "null")
        except ValueError:
            return
        if not nx or not nx.get("c") or time.time() - nx.get("at", 0) > 21 * 86400:
            return
        import datetime
        import eqplan
        reset = int(n.get("prospector_reset", 21600)) % 86400
        names = ("Shiny", "Glowy", "Starry")
        now = time.time()
        base = datetime.datetime.fromtimestamp(int(nx["at"]), eqplan.TZ).date()      # dzień 0 planu = data (Warszawa) jego zapisu
        today = datetime.datetime.fromtimestamp(now, eqplan.TZ).date()
        for cv in nx["c"]:
            day = base + datetime.timedelta(days=cv["d"])
            if day != today:
                continue
            r = calendar.timegm(day.timetuple()) + reset
            if now < r:
                continue
            key = f"notified:prospector:{day.isoformat()}{self.acct_sfx(tag)}"
            if get(c, key):
                continue
            self.send(n["service"], "Clash of Clans",
                      pre + f"Wydobywca jest gotowy: wymień dziś {cv['a']} {names[cv['f']]} na {cv['b']} {names[cv['g']]}.")
            c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), "true"))
            ui["eqlock"] = json.dumps({"k": eqplan.day_key(now), "f": cv["f"], "g": cv["g"]})
            c.execute("REPLACE INTO docs VALUES (?,?,?)", (ui_key(self.opt_player, tag), int(time.time()), json.dumps(ui)))
            c.commit()

    def notify_trader(self, c, n, tag, pre):
        """Handlarz: po tygodniowym resecie (EQ.tw = znacznik resetu z ustawien ekwipunku) wysyla przypomnienie o odbiorze oferty."""
        ui = get(c, ui_key(self.opt_player, tag)) or {}
        try:
            eq = json.loads(ui.get("eqp") or "null")
        except ValueError:
            return
        if not eq or not (eq.get("tr") or {}).get("on") or not eq.get("tw"):
            return
        cnt = (eq["tr"].get("n") or [0, 0, 0])
        if not any(cnt):
            return
        now = time.time()
        k = int((now - eq["tw"]) // 604800)
        r = eq["tw"] + k * 604800
        if k < 0 or now >= r + 12 * 3600:
            return
        key = f"notified:trader:{int(r)}{self.acct_sfx(tag)}"
        if get(c, key):
            return
        names = ("Shiny", "Glowy", "Starry")
        per = ((500, 350), (50, 300), (5, 350))
        txt = ", ".join(f"{per[o][0] * x} {names[o]} za {per[o][1] * x} medali" for o, x in enumerate(cnt) if x)
        self.send(n["service"], "Clash of Clans", pre + f"Handlarz: nowa oferta tygodniowa do odbioru ({txt}).")
        c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), "true"))
        c.commit()

    def notify_plan(self, c, n, tag, pre):
        """Powiadomienia wg planu: strona zapisuje w stanie widoku harmonogram (plnext); o czasie końca ulepszenia
        wysyłamy, co zgodnie z planem należy teraz uruchomić."""
        ui = get(c, ui_key(self.opt_player, tag)) or {}
        try:
            px = json.loads(ui.get("plnext") or "null")
        except ValueError:
            return
        if not px or not px.get("on"):
            return
        if (px.get("_t") or "").upper() != tag.upper():      # plan policzony dla innego konta albo bez znacznika
            return
        st = get(c, "settings") or {}
        if ((px.get("bb") or 0), (px.get("rb") or 0)) != boost_for(st, tag):
            return                                           # plan liczony przy innym Gold Passie - czasy nieaktualne
        row = c.execute("SELECT fetched FROM docs WHERE key=?", ("village:" + tag.lstrip("#").upper(),)).fetchone()
        if row and row[0] > px.get("at", 0):                 # nowszy eksport wioski niż plan - czekamy na przeliczenie
            return
        now = time.time()
        # tylko zdarzenia z przyszłości względem chwili policzenia planu; to, co wg eksportu skończyło się już wcześniej
        # (stary eksport), nie jest wiadomością o czymś, co dopiero się skończyło
        due = [e for e in px.get("ev", []) if px.get("at", 0) + 60 < e["t"] <= now < e["t"] + 6 * 3600]
        for e in due:
            key = f"notified:plan:{e['l']}:{e['t']}{self.acct_sfx(tag)}"
            if get(c, key):
                continue
            who = f" (tor {e['l']})"
            msg = pre + f"Skończyło się: {e['d']}{who}. " + (f"Zgodnie z planem włącz teraz: {e['n']}." if e.get("n") else
                                                       "W planie nie ma już nic dalej dla tego toru.")
            self.send(n["service"], "Clash of Clans", msg)
            c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), "true"))
            c.commit()

    @staticmethod
    def notify_eff(n, tag):
        """Ustawienia powiadomień konta: wartości z nacc[TAG] mają pierwszeństwo przed wspólnymi (domyślnymi)."""
        na = (n.get("nacc") or {}).get((tag or "").upper(), {})
        return dict(n, service=na.get("sv") or n.get("service", ""), helpers=na.get("h", n.get("helpers")),
                    prospector=na.get("p", n.get("prospector")), plan=na.get("u", True), on=na.get("w", n.get("on")),
                    hours=na.get("hr", n.get("hours", 2)), prospector_reset=na.get("rt", n.get("prospector_reset", 21600)))

    def notify_check(self, c, settings):
        """Powiadomienia każdego konta wg jego własnych ustawień; ostrzeżenie o wojnie dotyczy aktywnego konta."""
        n0 = settings.get("notify") or {}
        accts = settings.get("accounts") or []
        tags = [a["tag"] for a in accts] or [self.player]
        if self.player not in tags:
            tags.append(self.player)
        if self.notify_eff(n0, self.player).get("prospector") and self.notify_eff(n0, self.player).get("service"):
            try:
                self.refresh_eqplan(c)
            except Exception as e:
                print("Plan wymian:", e, flush=True)
        for tag in tags:
            n = self.notify_eff(n0, tag)
            if not n.get("service"):
                continue
            pre = ""
            if len(tags) > 1:
                pre = "[" + next((a.get("name") for a in accts if a["tag"] == tag and a.get("name")), tag) + "] "
            if n.get("helpers"):
                self.notify_helpers(c, n, tag, pre)
            if n.get("prospector"):
                self.notify_prospector(c, n, tag, pre)
                self.notify_trader(c, n, tag, pre)
            if n.get("plan"):
                self.notify_plan(c, n, tag, pre)
        n = self.notify_eff(n0, self.player)
        if not n.get("on") or not n.get("service"):
            return
        w = get(c, "war") or {}
        if w.get("state") != "inWar":
            return
        end = calendar.timegm(time.strptime(w["endTime"][:15], "%Y%m%dT%H%M%S"))
        left = end - time.time()
        if not 0 < left <= float(n.get("hours", 2)) * 3600:
            return
        key = "notified:" + w["endTime"] + self.acct_sfx(self.player)
        if get(c, key):
            return
        me = next((m for m in w["clan"]["members"] if m["tag"] == self.player), None)
        todo = w.get("attacksPerMember", 2) - len((me or {}).get("attacks", [])) if me else 0
        if todo <= 0:
            return
        h, m = int(left // 3600), int(left % 3600 // 60)
        pre = "[" + next((a.get("name") for a in accts if a["tag"] == self.player and a.get("name")), self.player) + "] " if len(tags) > 1 else ""
        self.send(n["service"], "Clash of Clans", pre + f"Wojna z {w['opponent']['name']} kończy się za {h} h {m} min, "
                  f"a masz do wykonania ataków: {todo}.")
        c.execute("REPLACE INTO docs VALUES (?,?,?)", (key, int(time.time()), "true"))
        c.commit()

    def api(self, path):
        req = urllib.request.Request(self.url + path, headers={
            "Authorization": "Bearer " + self.token, "Accept": "application/json", "User-Agent": "ha-coc/0.1"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def fetch(self, c, key, path, every):
        """Zwraca dokument; pobiera go tylko, gdy jest starszy niż `every` sekund."""
        row = c.execute("SELECT fetched FROM docs WHERE key=?", (key,)).fetchone()
        if row and not self.force and time.time() - row[0] < every:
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
            settings = self.apply_settings(c)
            base = "/clans/" + q(self.clan)
            clan = self.fetch(c, "clan", base, 1500)
            self.save_war(c, self.fetch(c, "war", base + "/currentwar", 500))
            self.cwl(c, base)
            self.fetch(c, "warlog", base + "/warlog?limit=50", 3500)
            self.fetch(c, "raids", base + "/capitalraidseasons?limit=10", 3500)
            self.fetch(c, "gp", "/goldpass/seasons/current", 21600)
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
            try:
                self.notify_check(c, settings)
            except Exception as e:
                self.error = "powiadomienie: " + repr(e)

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

    def wiki_check(self):
        """Raz na tydzień (albo na żądanie) odświeża koszty i czasy obron ze stron wiki."""
        with closing(db(self.path)) as c:
            st = get(c, "wikistatus") or {}
            if not self.wiki_force and time.time() < st.get("next", 0):
                return
            self.wiki_force = False
            new = wiki.refresh(c, village.G, village.SC, put, get)
            new["next"] = int(time.time()) + (wiki.INTERVAL if new["ok"] else 86400)   # po całkowitej porażce próba jutro
            put(c, "wikistatus", new)

    def loop(self):
        while True:
            self.force, self.pending = self.pending, False
            try:
                if self.token:
                    self.run_once()
                else:
                    self.error = "Brak klucza API w konfiguracji dodatku"
            except Exception as e:  # pętla nie może się zatrzymać
                self.error = repr(e)
            try:
                self.wiki_check()
            except Exception as e:
                print("Wiki:", repr(e))
            if self.error:
                print("Błąd:", self.error)
            self.last_run = int(time.time())
            self.force = False
            self.wake.wait(300)
            self.wake.clear()
