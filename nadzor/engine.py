"""Silnik nadzoru: co kilkadziesiąt sekund ocenia reguły, prowadzi listę alertów i wysyła powiadomienia."""
import fnmatch
import json
import os
import statistics
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import defaults
import ha

DATA = Path(os.environ.get("DATA_DIR", "/data"))
CYCLE = int(os.environ.get("CYCLE_SECONDS", "30"))
SEV_ORDER = {"critical": 0, "warn": 1, "info": 2}


def now_utc():
    return datetime.now(timezone.utc)


def dur(minutes):
    m = int(round(minutes))
    if m < 60:
        return f"{m} min"
    if m < 2880:
        return f"{m // 60} h {m % 60:02d} min"
    return f"{m // 1440} dni"


def problems(n):
    return f"{n} " + ("problem" if n == 1 else "problemy" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "problemów")


def match(entity, patterns):
    return any(fnmatch.fnmatchcase(entity, p) for p in patterns)


def num(text):
    try:
        v = float(text)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def percentile(values, p):
    v = sorted(values)
    return v[min(len(v) - 1, int(round((len(v) - 1) * p / 100)))]


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.cfg = self._load("config.json", None)
        self.cfg = defaults.clean(self.cfg) if self.cfg else defaults.default()
        self.st = self._load("state.json", {})
        for k, v in (("alerts", {}), ("log", []), ("pending", {}), ("events", {}), ("baseline", {}), ("actions", {}), ("missing", {})):
            self.st.setdefault(k, v)
        self.devnames, self.devtime = {}, 0
        self.linkc = {}
        self.status = {}
        self.tz = ZoneInfo("UTC")
        self.services = ([], 0)
        self.wake = threading.Event()
        self.learn_flag = threading.Event()

    # ---------- zapis ----------
    def _load(self, name, fallback):
        try:
            return json.loads((DATA / name).read_text())
        except (OSError, ValueError):
            return fallback

    def _save(self, name, obj):
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            tmp = DATA / (name + ".tmp")
            tmp.write_text(json.dumps(obj, ensure_ascii=False))
            tmp.replace(DATA / name)
        except OSError as e:
            print("zapis:", name, e, flush=True)

    def save_state(self):
        with self.lock:
            self._save("state.json", self.st)

    def set_config(self, cfg):
        with self.lock:
            self.cfg = defaults.clean(cfg)
            self._save("config.json", self.cfg)
        self.learn_flag.set()
        self.wake.set()

    def log(self, kind, title, text="", rule=""):
        self.st["log"].insert(0, {"t": now_utc().isoformat(timespec="seconds"), "kind": kind, "title": title, "text": text, "rule": rule})
        del self.st["log"][300:]

    # ---------- pomocnicze ----------
    def device_names(self, entities):
        """Nazwa urządzenia dla każdej encji (z rejestru HA); encje bez urządzenia mają pustą nazwę."""
        todo = [e for e in entities if e not in self.devnames or time.time() - self.devnames[e][1] > 3600]
        for i in range(0, len(todo), 60):
            part = todo[i:i + 60]
            text = ha.template("".join("{% set d = device_id('" + e + "') %}" + e + "|{{ (device_attr(d, 'name_by_user') or device_attr(d, 'name')) if d else '' }}\n"
                                       for e in part))
            if text is None:
                continue
            got = dict(line.split("|", 1) for line in text.splitlines() if "|" in line)
            for e in part:
                self.devnames[e] = (got.get(e, "").strip(), time.time())
        return {e: self.devnames.get(e, ("", 0))[0] for e in entities}

    def links(self, entities):
        """Dla każdej encji: nazwa, id urządzenia (do odnośnika w HA)."""
        todo = [e for e in entities if e not in self.linkc or time.time() - self.linkc[e][1] > 3600]
        for i in range(0, len(todo), 40):
            part = todo[i:i + 40]
            text = ha.template("".join("{% set d = device_id('" + e + "') %}" + e + "|{{ state_attr('" + e + "','friendly_name') or '' }}|{{ d or '' }}|{{ (device_attr(d,'manufacturer') or '') if d else '' }}|{{ ((device_attr(d,'name_by_user') or device_attr(d,'name')) if d else '') }}\n" for e in part))
            if text is None:
                continue
            for line in text.splitlines():
                p = line.split("|")
                if len(p) >= 5:
                    self.linkc[p[0]] = ({"entity": p[0], "name": p[1].strip(), "device_id": p[2].strip(), "maker": p[3].strip(), "device": "|".join(p[4:]).strip()}, time.time())
        return [self.linkc.get(e, ({"entity": e, "name": "", "device_id": "", "device": ""}, 0))[0] for e in entities]

    def series(self, entity, days):
        out, end = [], now_utc()
        start = end - timedelta(days=days)
        while start < end:
            nxt = min(end, start + timedelta(days=3))
            out += ha.history(entity, start, nxt)
            start = nxt
            time.sleep(0.05)
        out.sort()
        return out

    def learn(self, entity, kind, thr=None):
        """Typowy czas trwania stanu (kind on/below) albo rozkład wartości (stats) z ostatnich tygodni."""
        seq = self.series(entity, 21 if kind != "stats" else 7)
        if kind == "stats":
            vals = [v for _, s in seq if (v := num(s)) is not None]
            if len(vals) < 20:
                return {"n": len(vals)}
            med = statistics.median(vals)
            return {"n": len(vals), "median": med, "mad": statistics.median(abs(v - med) for v in vals)}
        flag = (lambda s: s == "on") if kind == "on" else (lambda s: (num(s) is not None and num(s) < thr))
        durs, begin = [], None
        for t, s in seq:
            if flag(s) and begin is None:
                begin = t
            elif not flag(s) and begin is not None and s not in ("unavailable", "unknown"):
                durs.append((t - begin) / 60)
                begin = None
            elif s in ("unavailable", "unknown"):
                begin = None
        if len(durs) < 3:
            return {"n": len(durs)}
        return {"n": len(durs), "p95": percentile(durs, 95), "median": statistics.median(durs)}

    def learn_all(self):
        with self.lock:
            rules = [r for r in self.cfg["rules"] if r["enabled"]]
        for r in rules:
            p = r["params"]
            jobs = []
            if r["type"] == "light_long":
                jobs = [(e, "on", None) for e in p["entities"] if "*" not in e]
            elif r["type"] == "cold_room":
                jobs = [(x["entity"], "below", p["min_temp"]) for x in p["rooms"]]
            elif r["type"] == "phases":
                jobs = [(x["power"], "stats", None) for x in p["phases"]]
            elif r["type"] == "metric":
                jobs = [(m["entity"], "stats", None) for m in p["metrics"] if m["anomaly"]]
            for e, kind, thr in jobs:
                key = f"{kind}:{e}:{thr}"
                old = self.st["baseline"].get(key)
                if old and time.time() - old.get("ts", 0) < 20 * 3600:
                    continue
                try:
                    b = self.learn(e, kind, thr)
                    b["ts"] = time.time()
                    with self.lock:
                        self.st["baseline"][key] = b
                except Exception as ex:  # noqa: BLE001
                    print("uczenie:", e, ex, flush=True)
        self.save_state()

    def base(self, entity, kind, thr=None):
        return self.st["baseline"].get(f"{kind}:{entity}:{thr}") or {}

    # ---------- reguły ----------
    def evaluate(self, r, c):
        return getattr(self, "rule_" + r["type"])(r, r["params"], c)

    def nm(self, c, e):
        s = c["states"].get(e)
        return (s and s["attr"].get("friendly_name")) or e

    def mins_since(self, c, e, field="changed"):
        s = c["states"].get(e)
        t = s and s[field]
        return None if t is None else (c["now"] - t).total_seconds() / 60

    def rule_offline(self, r, p, c):
        cand = {}
        for e, s in c["states"].items():
            if s["state"] != "unavailable" or s["attr"].get("restored") or match(e, p["ignore"]):
                continue
            if e.split(".")[0] in p["domains"] or match(e, p["watch"]):
                m = self.mins_since(c, e)
                if m is not None and m >= p["minutes"]:
                    cand[e] = m
        devs = self.device_names(list(cand))
        groups = {}
        for e, m in cand.items():
            groups.setdefault(devs.get(e) or e, []).append((e, m))
        out = []
        for name, items in groups.items():
            ents = [e for e, _ in items]
            title = f"{self.nm(c, ents[0]) if len(items) == 1 and name == ents[0] else name} - brak odpowiedzi"
            text = f"Niedostępne od {dur(max(m for _, m in items))}" + (f" ({len(items)} encji)" if len(items) > 1 else "") + ". Sprawdź zasilanie, sieć lub aktualizację."
            out.append({"key": f"offline:{name}", "title": title, "text": text, "entities": ents})
        return out

    def rule_battery(self, r, p, c):
        out = []
        for e, s in c["states"].items():
            dom, cls = e.split(".")[0], s["attr"].get("device_class")
            if cls != "battery" or match(e, p["ignore"]):
                continue
            if dom == "sensor":
                v = num(s["state"])
                if v is not None and v < p["threshold"]:
                    out.append({"key": f"battery:{e}", "title": f"Słaba bateria: {self.nm(c, e)}", "text": f"Poziom {v:g}%. Czas wymienić baterię.", "entities": [e]})
                elif s["state"] in ("unavailable", "unknown"):
                    m = self.mins_since(c, e)
                    if m is not None and m >= p["gone_hours"] * 60:
                        out.append({"key": f"batterygone:{e}", "title": f"Brak odczytu baterii: {self.nm(c, e)}", "sev": "info",
                                    "text": f"Czujnik nie odpowiada od {dur(m)} - może rozładowana bateria.", "entities": [e]})
            elif dom == "binary_sensor" and s["state"] == "on":
                out.append({"key": f"battery:{e}", "title": f"Słaba bateria: {self.nm(c, e)}", "text": "Urządzenie zgłasza słabą baterię.", "entities": [e]})
        return out

    def reported(self, entities):
        """{encja: timestamp ostatniego last_reported} z szablonu HA; pusty słownik przy błędzie."""
        ents = [e for e in dict.fromkeys(entities) if e]
        if not ents:
            return {}
        tpl = "".join("{{ '%s' }}|{{ as_timestamp(states['%s'].last_reported, 0) if states['%s'] else 0 }}\n" % (e, e, e) for e in ents)
        out = {}
        for line in (ha.template(tpl) or "").splitlines():
            k, _, v = line.partition("|")
            try:
                if float(v) > 0:
                    out[k.strip()] = float(v)
            except ValueError:
                pass
        return out

    def rule_stale(self, r, p, c):
        out = []
        rep = self.reported([x["source"] for x in p.get("sources", [])])   # REST /states nie zwraca last_reported - pytamy szablonem
        for e in p["entities"]:
            s = c["states"].get(e)
            if s is None or match(e, p["ignore"]):
                continue
            m = self.mins_since(c, e, "changed" if s["state"] in ("unavailable", "unknown") else "updated")
            for x in p.get("sources", []):                 # czujnik wyliczany z termostatu żyje, gdy termostat raportuje
                if x["entity"] == e and (src := c["states"].get(x["source"])) and src["state"] not in ("unavailable", "unknown"):
                    alt = (c["now"].timestamp() - rep[x["source"]]) / 60 if x["source"] in rep else self.mins_since(c, x["source"], "reported")
                    m = alt if m is None or (alt is not None and alt < m) else m
            if m is not None and m >= p["hours"] * 60:
                out.append({"key": f"stale:{e}", "title": f"Brak odczytów: {self.nm(c, e)}",
                            "text": f"Ostatni odczyt {dur(m)} temu. Sprawdź baterie albo łączność urządzenia.", "entities": [e]})
        return out

    def pending(self, key, active, c, since=None):
        """Od kiedy (minuty) warunek jest spełniony; None, gdy nie jest. since - najlepsze znane początkowe zdarzenie."""
        pend = self.st["pending"]
        if not active:
            pend.pop(key, None)
            return None
        t = pend.setdefault(key, (since if since and since < c["now"] else c["now"]).isoformat())
        return (c["now"] - datetime.fromisoformat(t)).total_seconds() / 60

    def rule_cold_room(self, r, p, c):
        out, hour = [], c["local"].hour + c["local"].minute / 60
        for room in p["rooms"]:
            e = room["entity"]
            s = c["states"].get(e)
            v = num(s["state"]) if s else None
            if v is None or match(e, p["ignore"]):
                self.st["pending"].pop(f"cold:{e}", None)
                continue
            in_hours = p["from_hour"] <= hour < p["to_hour"] if p["from_hour"] <= p["to_hour"] else not (p["to_hour"] <= hour < p["from_hour"])
            m = self.pending(f"cold:{e}", v < p["min_temp"] and in_hours, c, s["changed"])
            if m is None:
                continue
            b = self.base(e, "below", p["min_temp"])
            allowed = max(p["floor_minutes"], b["p95"] * p["mult"]) if b.get("p95") else p["floor_minutes"] * 2
            if m >= allowed:
                typ = f" (zwykle do {dur(b['p95'])})" if b.get("p95") else ""
                out.append({"key": f"cold:{e}", "title": f"Zimno: {room['name'] or self.nm(c, e)} {v:g}°C",
                            "text": f"Poniżej {p['min_temp']:g}°C od {dur(m)}{typ}. Sprawdź termostat i grzejnik.", "entities": [e]})
        return out

    def cause(self, entity, start, end):
        try:
            for row in ha.logbook(entity, start - timedelta(seconds=5), end):
                if row.get("entity_id") == entity and row.get("state") == "on":
                    if row.get("context_entity_id_name") or row.get("context_name"):
                        return "wywołane przez " + (row.get("context_entity_id_name") or row.get("context_name"))
                    if row.get("context_service"):
                        return f"wywołane usługą {row.get('context_domain', '')}.{row['context_service']}"
                    if row.get("context_user_id"):
                        return "włączone ręcznie z aplikacji lub panelu"
                    return "włączone przez przełącznik lub czujnik"
        except Exception:  # noqa: BLE001
            pass
        return ""

    def rule_light_day(self, r, p, c):
        out, up = [], c["sun_up"] and c["sun_elev"] >= p["sun_elevation"]
        last = c["last_check"]
        for e in p["entities"]:
            s = c["states"].get(e)
            if s is None or match(e, p["ignore"]):
                continue
            if up and last is not None:
                prev = None
                for t, st in ha.history(e, last - timedelta(seconds=45), c["now"]):
                    if st == "on" and prev != "on" and t >= last.timestamp() - 40:
                        when = datetime.fromtimestamp(t, c["tz"])
                        why = self.cause(e, datetime.fromtimestamp(t, timezone.utc), c["now"])
                        key = f"lightdayev:{e}:{int(t)}"
                        self.st["events"][key] = {"until": (c["now"] + timedelta(minutes=p["ttl_minutes"])).isoformat(), "rule": r["id"], "finding": {
                            "key": key, "title": f"Światło w dzień: {self.nm(c, e)}", "entities": [e],
                            "text": f"Włączyło się o {when:%H:%M}, gdy jest dzień" + (f" ({why})." if why else ".")}}
                    prev = st
            if up and s["state"] == "on":
                m = self.mins_since(c, e)
                if m is not None and m >= p["on_minutes"]:
                    out.append({"key": f"lightday:{e}", "title": f"Światło świeci w dzień: {self.nm(c, e)}",
                                "text": f"Włączone od {dur(m)}, a słońce jest nad horyzontem.", "entities": [e]})
        return out

    def rule_light_long(self, r, p, c):
        out = []
        over = {o["entity"]: o["minutes"] for o in p["overrides"]}
        for e in p["entities"]:
            for ent in ([e] if "*" not in e else [x for x in c["states"] if fnmatch.fnmatchcase(x, e)]):
                s = c["states"].get(ent)
                if s is None or s["state"] != "on" or match(ent, p["ignore"]):
                    continue
                m = self.mins_since(c, ent)
                if m is None:
                    continue
                b = self.base(ent, "on")
                if ent in over:
                    allowed, typ = over[ent], ""
                elif b.get("p95"):
                    allowed, typ = min(p["cap_minutes"], max(p["floor_minutes"], b["p95"] * p["mult"])), f" (zwykle do {dur(b['p95'])})"
                else:
                    allowed, typ = max(p["floor_minutes"], 60), ""
                hr = c["local"].hour + c["local"].minute / 60
                nf, nt = p.get("night_from", 0), p.get("night_to", 5)
                in_night = nf <= hr < nt if nf <= nt else not (nt <= hr < nf)
                if in_night:
                    for o in p.get("night_limits", []):
                        if o["entity"] == ent:
                            allowed = min(allowed, o["minutes"])
                            typ = f" (limit nocny {dur(o['minutes'])})"
                if m < allowed:
                    continue
                f = {"key": f"lightlong:{ent}", "title": f"Za długo świeci: {self.nm(c, ent)}", "entities": [ent],
                     "text": f"Świeci od {dur(m)}{typ}."}
                if ent in p["auto_off"]:
                    f["turn_off"] = ent
                out.append(f)
        return out

    def rule_expected(self, r, p, c):
        out = []
        for pat in p["entities"]:
            for e, s in c["states"].items():
                if not fnmatch.fnmatchcase(e, pat) or match(e, p["ignore"]) or s["state"] == p["expected"]:
                    continue
                m = self.mins_since(c, e)
                if m is not None and m >= p["minutes"]:
                    out.append({"key": f"expected:{e}", "title": f"{self.nm(c, e)}: stan '{s['state']}'",
                                "text": f"Powinno być '{p['expected']}', a jest '{s['state']}' od {dur(m)}.", "entities": [e]})
        return out

    ERR_PL = {"Adaptation issue": "problem z adaptacją zaworu głowicy", "Paired TRV adaptation issue": "sparowana głowica ma problem z adaptacją zaworu"}

    def rule_problem(self, r, p, c):
        """Czujniki problemu z listą błędów w atrybucie 'errors' (Salus). Błąd miga, więc alert jest podtrzymywany."""
        seen, out = self.st.setdefault("problem_seen", {}), []
        for e, s in c["states"].items():
            errs = s["attr"].get("errors")
            if not e.startswith("binary_sensor.") or s["attr"].get("device_class") != "problem" or not isinstance(errs, list) or match(e, p["ignore"]):
                continue
            if s["state"] == "on" and errs:
                m = self.mins_since(c, e)
                if m is not None and m >= p["minutes"]:
                    seen[e] = {"t": c["now"].isoformat(), "errors": [str(x) for x in errs]}
            last = seen.get(e)
            if not last:
                continue
            age = (c["now"] - datetime.fromisoformat(last["t"])).total_seconds() / 60
            if age <= p["hold_minutes"]:
                txt = "; ".join(self.ERR_PL.get(x, x) for x in last["errors"])
                now_on = s["state"] == "on"
                out.append({"key": f"problem:{e}", "title": f"Błąd: {self.nm(c, e).removesuffix(' Problem')}",
                            "text": f"{txt[:1].upper() + txt[1:]}. " + ("Trwa teraz." if now_on else f"Ostatnio {dur(age)} temu (błąd miga)."), "entities": [e]})
            else:
                seen.pop(e, None)
        return out

    def rule_phases(self, r, p, c):
        out = []
        for ph in p["phases"]:
            pw, vo = ph["power"], ph["voltage"]
            if match(pw, p["ignore"]):
                continue
            sp, sv = c["states"].get(pw), c["states"].get(vo)
            v, w = (num(sv["state"]) if sv else None), (num(sp["state"]) if sp else None)
            why = None
            if sv is not None and v is not None and v < p["volt_min"]:
                why = f"napięcie {v:.0f} V"
            elif w is not None and w < p["zero_w"]:
                med = self.base(pw, "stats").get("median")
                if med is not None and med > p["min_base_w"]:
                    why = f"pobór {w:.1f} W (zwykle ok. {med:.0f} W)"
            m = self.pending(f"phase:{pw}", why is not None, c)
            if m is not None and m >= p["minutes"]:
                out.append({"key": f"phase:{pw}", "title": f"{ph['name']}: zanik prądu",
                            "text": f"{why}, od {dur(m)}. Sprawdź różnicówkę i bezpieczniki.", "entities": [pw, vo]})
        return out

    def rule_metric(self, r, p, c):
        out = []
        for mt in p["metrics"]:
            e = mt["entity"]
            s = c["states"].get(e)
            v = num(s["state"]) if s else None
            if v is None or match(e, p["ignore"]):
                self.st["pending"].pop(f"metric:{e}", None)
                continue
            unit, why = s["attr"].get("unit_of_measurement", ""), None
            if mt["max"] is not None and v > mt["max"]:
                why = f"powyżej limitu {mt['max']:g}{unit}"
            elif mt["min"] is not None and v < mt["min"]:
                why = f"poniżej limitu {mt['min']:g}{unit}"
            elif mt["anomaly"]:
                b = self.base(e, "stats")
                if b.get("median") is not None:
                    spread = max(1.4826 * b["mad"], abs(b["median"]) * 0.05, 1.0)
                    if abs(v - b["median"]) > p["sigma"] * spread:
                        why = f"nietypowo (zwykle ok. {b['median']:.1f}{unit})"
            m = self.pending(f"metric:{e}", why is not None, c)
            if m is not None and m >= p["minutes"]:
                out.append({"key": f"metric:{e}", "title": f"{mt['name'] or self.nm(c, e)}: {v:.1f}{unit}",
                            "text": f"Wartość {why} od {dur(m)}.", "entities": [e]})
        return out

    # ---------- alerty i powiadomienia ----------
    def quiet(self, local, st):
        h = local.strftime("%H:%M")
        a, b = st["quiet_from"], st["quiet_to"]
        return (a <= h < b) if a <= b else (h >= a or h < b)

    def route(self, target):
        """Ustawienia odbiorcy: które ważności i które reguły ma dostawać (domyślnie wszystko)."""
        r = (self.cfg["settings"].get("routes") or {}).get(target) or {}
        sev = r.get("sev")
        return (set(SEV_ORDER) if sev is None else set(sev)), set(r.get("off_rules") or [])

    @staticmethod
    def compose(items, title=None):
        """Jedna wiadomość z listy alertów: pojedynczy alert zachowuje swój tytuł, kilka - zbiorczą listę."""
        if len(items) == 1 and not title:
            a = items[0]
            return a["title"], a["text"] + (" (przypomnienie)" if a.get("notified") else ""), a["sev"], "nadzor_" + a["key"]
        sev = "critical" if any(a["sev"] == "critical" for a in items) else min((a["sev"] for a in items), key=lambda x: SEV_ORDER[x])
        lines = [f"- {a['title']}" + (f": {a['text']}" if len(items) <= 4 else "") for a in items[:10]]
        if len(items) > 10:
            lines.append(f"...i {len(items) - 10} więcej")
        return title or f"Nadzór: {problems(len(items))}", "\n".join(lines), sev, f"nadzor_batch_{int(time.time())}"

    URLS = {"cold": "/dashboard-aplikacje/instalacje#ogrzewanie", "stale": "/dashboard-aplikacje/instalacje#ogrzewanie",
            "problem": "/dashboard-aplikacje/instalacje#ogrzewanie", "phase": "/dashboard-aplikacje/instalacje#energia"}

    def url_for(self, items):
        """Strona, którą ma otworzyć dotknięcie powiadomienia: dotyczącą problemu, a przy mieszanych - Nadzór."""
        pages = {self.URLS.get(a["key"].split(":", 1)[0], "/dashboard-aplikacje/nadzor") for a in items}
        return pages.pop() if len(pages) == 1 else "/dashboard-aplikacje/nadzor"

    def push(self, target, title, message, sev, tag, url="/dashboard-aplikacje/nadzor"):
        dom, name = target.split(".", 1)
        data = {"tag": tag, "group": "nadzor", "url": url, "clickAction": url, "push": {"thread-id": "nadzor"}}    # group/clickAction: Android, thread-id/url: iOS
        if sev == "critical":
            data.update({"ttl": 0, "priority": "high", "importance": "high"})
            data["push"]["interruption-level"] = "time-sensitive"
        return ha.service(dom, name, {"title": title, "message": message, "data": data})

    def send_alerts(self, items, title=None):
        """Wysyła alerty jako jedną wiadomość do każdego odbiorcy (z jego własnym filtrem). True = załatwione."""
        st = self.cfg["settings"]
        if not items:
            return True
        ok, tried = False, False
        for t in st["targets"]:
            sevs, off = self.route(t)
            mine = [a for a in items if a["sev"] in sevs and a.get("rule") not in off]
            if not mine:
                continue
            tried = True
            ok = self.push(t, *self.compose(mine, title), url=self.url_for(mine)) or ok
        if st["persistent"] or not st["targets"]:
            ttl, msg, _, tag = self.compose(items, title)
            tried = True
            ok = ha.service("persistent_notification", "create", {"title": ttl, "message": msg, "notification_id": tag}) or ok
        return ok or not tried            # nikt nie chce tych alertów - nie ponawiaj w nieskończoność

    def send_test(self, target=None):
        ok = False
        for t in ([target] if target else self.cfg["settings"]["targets"]):
            if t in self.cfg["settings"]["targets"]:
                ok = self.push(t, "Nadzór: test powiadomienia", "Jeśli to widzisz, powiadomienia działają.", "warn", "nadzor_test") or ok
        if not target and (self.cfg["settings"]["persistent"] or not self.cfg["settings"]["targets"]):
            ok = ha.service("persistent_notification", "create", {"title": "Nadzór: test powiadomienia", "message": "Jeśli to widzisz, powiadomienia działają.", "notification_id": "nadzor_test"}) or ok
        return ok

    def reconcile(self, findings, c):
        st, cfg = self.st, self.cfg["settings"]
        now, first = c["now"], not self.st.get("started")
        alerts = st["alerts"]
        seen, resolved = set(), []
        for f in findings:
            key = f["key"]
            seen.add(key)
            st["missing"].pop(key, None)
            a = alerts.get(key)
            if a is None:
                a = alerts[key] = {"key": key, "first": now.isoformat(timespec="seconds"), "notified": None, "reminded": None, "ack_until": None}
                self.log("alert", f["title"], f["text"], f["rule"])
            a.update({k: f[k] for k in ("rule", "sev", "title", "text", "entities")})
            a["last"] = now.isoformat(timespec="seconds")
        for key in list(alerts):
            if key in seen:
                continue
            st["missing"][key] = st["missing"].get(key, 0) + 1
            if st["missing"][key] >= 3:
                a = alerts.pop(key)
                st["missing"].pop(key, None)
                self.log("resolved", a["title"], "Wróciło do normy.", a["rule"])
                if cfg["notify_resolved"] and a.get("notified") and a["sev"] != "info":
                    resolved.append({"key": key, "title": a["title"], "text": "Wróciło do normy.", "sev": a["sev"], "rule": a.get("rule"), "notified": None})
        if resolved:
            self.send_alerts(resolved, "Nadzór: wróciło do normy" + (f" ({len(resolved)})" if len(resolved) > 1 else ""))
        if first:
            # pierwsze uruchomienie: bieżące problemy nie spadają lawiną - jedno podsumowanie
            for a in alerts.values():
                a["notified"] = now.isoformat(timespec="seconds")
            st["started"] = now.isoformat()
            act = [dict(a, notified=None) for a in sorted(alerts.values(), key=lambda a: SEV_ORDER[a["sev"]]) if a["sev"] != "info"]
            if act:
                self.send_alerts(act, f"Nadzór uruchomiony: {problems(len(act))} na starcie")
            return
        due = []
        quiet = self.quiet(c["local"], cfg)
        for a in alerts.values():
            if a.get("ack_until") and a["ack_until"] > now.isoformat():
                continue
            if a["sev"] == "info":
                continue
            if a["notified"] is None:
                if a["sev"] == "critical" or not quiet:
                    due.append(a)
            elif cfg["renotify_hours"] and (a["sev"] == "critical" or not quiet):
                last = datetime.fromisoformat(a.get("reminded") or a["notified"])
                if (now - last).total_seconds() > cfg["renotify_hours"] * 3600:
                    due.append(a)
        # zbieramy alerty przez chwilę i wysyłamy jedną wiadomość; krytyczne nie czekają
        if due:
            since = datetime.fromisoformat(st["due_since"]) if st.get("due_since") else now
            st["due_since"] = since.isoformat(timespec="seconds")
            if any(a["sev"] == "critical" for a in due) or (now - since).total_seconds() >= cfg["batch_minutes"] * 60:
                if self.send_alerts(due):
                    for a in due:
                        a["reminded"] = now.isoformat(timespec="seconds")
                        a["notified"] = a["notified"] or a["reminded"]
                    st["due_since"] = None
        else:
            st["due_since"] = None
        # podsumowanie dnia: informacje zbiera jedna wiadomość o zadanej godzinie
        today = c["local"].strftime("%Y-%m-%d")
        if c["local"].strftime("%H:%M") >= cfg["digest_time"] and st.get("digest") != today:
            infos = [a for a in alerts.values() if a["sev"] == "info" and not a.get("notified")]
            st["digest"] = today
            if infos:
                if self.send_alerts([dict(a, notified=None) for a in infos], f"Nadzór: {len(infos)} informacji"):
                    for a in infos:
                        a["notified"] = now.isoformat(timespec="seconds")

    def actions(self, findings, c):
        for f in findings:
            ent = f.get("turn_off")
            if not ent or ent.split(".")[0] not in ("light", "switch", "fan"):
                continue
            rec = self.st["actions"].get(f["key"], {"n": 0, "t": 0})
            if rec["n"] >= 3 or time.time() - rec["t"] < 600:
                continue
            ok = ha.service(ent.split(".")[0], "turn_off", {"entity_id": ent})
            self.st["actions"][f["key"]] = {"n": rec["n"] + 1, "t": time.time()}
            self.log("action", f"Wyłączono: {self.nm(c, ent)}", f["text"], f["rule"])
            f["text"] += " Wyłączone automatycznie." if ok else " Nie udało się wyłączyć automatycznie."

    # ---------- cykl ----------
    def cycle(self):
        states = ha.states()
        with self.lock:
            if states is None:
                self.st["ha_ok"] = False
                return
            self.st["ha_ok"] = True
            now = now_utc()
            if self.tz.key == "UTC":
                try:
                    self.tz = ZoneInfo(ha.config().get("time_zone") or "UTC")
                except Exception:  # noqa: BLE001
                    pass
            sun = states.get("sun.sun")
            last = datetime.fromisoformat(self.st["last_check"]) if self.st.get("last_check") else None
            c = {"states": states, "now": now, "tz": self.tz, "local": now.astimezone(self.tz), "last_check": last,
                 "sun_up": bool(sun and sun["state"] == "above_horizon"), "sun_elev": num(sun["attr"].get("elevation")) if sun else 0.0}
            c["sun_elev"] = c["sun_elev"] if c["sun_elev"] is not None else 0.0
            findings, status = [], {}
            for r in self.cfg["rules"]:
                if not r["enabled"]:
                    continue
                try:
                    res = self.evaluate(r, c)
                    status[r["id"]] = {"n": len(res), "error": ""}
                except Exception as ex:  # noqa: BLE001
                    print("reguła", r["id"], ex, flush=True)
                    status[r["id"]] = {"n": 0, "error": str(ex)[:120]}
                    continue
                for f in res:
                    if f["entities"] and all(match(e, r["params"].get("ignore", [])) for e in f["entities"]):
                        continue
                    f.setdefault("sev", r["severity"])
                    f["rule"] = r["id"]
                    findings.append(f)
            for key, ev in list(self.st["events"].items()):
                if ev["until"] < now.isoformat():
                    del self.st["events"][key]
                    continue
                if any(r["id"] == ev["rule"] and r["enabled"] for r in self.cfg["rules"]):
                    f = dict(ev["finding"])
                    rule = next(r for r in self.cfg["rules"] if r["id"] == ev["rule"])
                    f.update({"sev": rule["severity"], "rule": ev["rule"]})
                    findings.append(f)
            self.actions(findings, c)
            self.reconcile(findings, c)
            self.st["last_check"] = now.isoformat()
            self.st["last_run"] = now.isoformat(timespec="seconds")
            self.status = status
            self._save("state.json", self.st)

    def loop(self):
        while True:
            try:
                self.cycle()
            except Exception as ex:  # noqa: BLE001
                print("cykl:", ex, flush=True)
            self.wake.wait(CYCLE)
            self.wake.clear()

    def learner(self):
        time.sleep(8)
        while True:
            try:
                self.learn_all()
            except Exception as ex:  # noqa: BLE001
                print("uczenie:", ex, flush=True)
            self.learn_flag.wait(3 * 3600)
            self.learn_flag.clear()

    def notify_services(self):
        if time.time() - self.services[1] > 300:
            names = ["notify." + s for s in ha.services("notify") if s.startswith("mobile_app_") or s in ("notify", "all_devices")]
            self.services = (names, time.time())
        return self.services[0]

    def start(self):
        if not self.cfg["settings"]["targets"] and not self.st.get("targets_init"):
            # pierwsze uruchomienie: powiadomienia na wszystkie telefony z aplikacją HA
            self.cfg["settings"]["targets"] = [n for n in self.notify_services() if n.startswith("notify.mobile_app_")]
            self.st["targets_init"] = True
            self._save("config.json", self.cfg)
        threading.Thread(target=self.loop, daemon=True).start()
        threading.Thread(target=self.learner, daemon=True).start()
