"""Rodzaje reguł (opis pól do formularza i walidacji) oraz domyślna konfiguracja."""
import copy
import re

SEVERITIES = {"info": "Informacja (w podsumowaniu dnia)", "warn": "Ostrzeżenie (z godzinami ciszy)", "critical": "Krytyczne (zawsze od razu)"}
PATTERN = re.compile(r"^[a-z0-9_.*?\[\]-]{1,120}$")


def n(k, label, lo, hi, help="", opt=False):
    return {"k": k, "label": label, "kind": "number", "min": lo, "max": hi, "help": help, "opt": opt}


def lst(k, label, pick="entity", help=""):
    return {"k": k, "label": label, "kind": "list", "pick": pick, "help": help}


IGNORE = lst("ignore", "Ignoruj (encje lub wzorce, np. *kamera*)", help="Co ma zostać pominięte przez tę regułę.")

TYPES = {
    "offline": {"label": "Urządzenia niedostępne", "desc": "Zgłasza urządzenia, które przestały odpowiadać (np. wentylator w garażu po aktualizacji). Encje jednego urządzenia łączy w jeden alert.",
                "fields": [n("minutes", "Niedostępne dłużej niż (min)", 1, 10080), lst("domains", "Sprawdzaj domeny", "domain", "np. light, switch, fan, climate"),
                           lst("watch", "Zawsze sprawdzaj (encje lub wzorce)"), IGNORE]},
    "battery": {"label": "Baterie", "desc": "Niski poziom baterii oraz czujniki, które od dawna nie raportują poziomu baterii.",
                "fields": [n("threshold", "Ostrzegaj poniżej (%)", 1, 90), n("gone_hours", "Brak odczytu baterii dłużej niż (h)", 1, 720), IGNORE]},
    "stale": {"label": "Czujniki bez odczytów", "desc": "Czujnik, który od dawna nie przysłał nowej wartości - zwykle rozładowana bateria albo utracona łączność (np. termostat).",
              "fields": [lst("entities", "Czujniki"), n("hours", "Brak odczytów dłużej niż (h)", 1, 720, "Termostaty raportują co ok. 2 h."),
                           {"k": "sources", "label": "Źródła czujników (np. termostat)", "kind": "objects", "sub": [{"k": "entity", "label": "Czujnik", "kind": "entity"}, {"k": "source", "label": "Źródło (żyje = czujnik żyje)", "kind": "entity"}]}, IGNORE]},
    "cold_room": {"label": "Zimno w pokojach", "desc": "Temperatura poniżej progu dłużej niż zwykle. Typowy czas uczy się z historii, więc jednorazowe spadki nie alarmują.",
                  "fields": [{"k": "rooms", "label": "Pokoje", "kind": "objects", "sub": [{"k": "entity", "label": "Czujnik temperatury", "kind": "entity"}, {"k": "name", "label": "Nazwa", "kind": "text"}]},
                             n("min_temp", "Próg temperatury (°C)", 5, 30), n("floor_minutes", "Najkrótszy czas do alarmu (min)", 5, 1440),
                             n("mult", "Mnożnik typowego czasu", 1, 10), n("from_hour", "Sprawdzaj od godziny", 0, 24), n("to_hour", "Sprawdzaj do godziny", 0, 24), IGNORE]},
    "light_day": {"label": "Światła w dzień", "desc": "Światło włączone, gdy słońce jest nad horyzontem - sprawdza także krótkie włączenia i podaje, kto je wywołał.",
                  "fields": [lst("entities", "Światła"), n("sun_elevation", "Dzień = słońce wyżej niż (°)", -10, 40), n("on_minutes", "Zgłaszaj, gdy świeci dłużej niż (min)", 1, 600),
                             n("ttl_minutes", "Utrzymuj alert po krótkim włączeniu (min)", 1, 1440), IGNORE]},
    "light_long": {"label": "Zbyt długo włączone światła", "desc": "Światło świeci dłużej, niż zwykle. Typowy czas uczy się z historii. Może też wyłączyć światło samo.",
                   "fields": [lst("entities", "Światła"), n("floor_minutes", "Najkrótszy czas do alarmu (min)", 1, 1440), n("mult", "Mnożnik typowego czasu", 1, 10),
                              n("cap_minutes", "Najdłuższy dopuszczalny czas (min)", 5, 2880), lst("auto_off", "Wyłączaj automatycznie (tylko te światła)"),
                              {"k": "overrides", "label": "Własne limity (min)", "kind": "objects", "sub": [{"k": "entity", "label": "Światło", "kind": "entity"}, {"k": "minutes", "label": "Limit (min)", "kind": "number", "min": 1, "max": 2880}]},
                              n("night_from", "Noc od (godz.)", 0, 24), n("night_to", "Noc do (godz.)", 0, 24),
                              {"k": "night_limits", "label": "Limity nocne (min)", "kind": "objects", "sub": [{"k": "entity", "label": "Światło", "kind": "entity"}, {"k": "minutes", "label": "Limit (min)", "kind": "number", "min": 1, "max": 2880}]}, IGNORE]},
    "expected": {"label": "Oczekiwany stan", "desc": "Pilnuje, żeby wskazane encje miały określony stan (np. powiadomienia Frigate włączone, UPS nie na baterii).",
                 "fields": [lst("entities", "Encje lub wzorce (np. switch.*_notifications)"), {"k": "expected", "label": "Oczekiwany stan", "kind": "text"},
                            n("minutes", "Inny stan dłużej niż (min)", 0, 10080), IGNORE]},
    "problem": {"label": "Błędy głowic i termostatów", "desc": "Czujniki problemu (np. Salus: 'Adaptation issue' głowicy grzejnika), które zgłaszają błąd. Alert trzyma się przez czas podtrzymania, bo błąd potrafi migać (kilkanaście minut co godzinę).",
                "fields": [n("minutes", "Błąd trwa dłużej niż (min)", 1, 1440), n("hold_minutes", "Podtrzymaj alert po zniknięciu błędu (min)", 0, 1440, "Błąd głowicy bywa przerywany - dzięki temu alert nie miga."), IGNORE]},
    "phases": {"label": "Zanik prądu na fazie", "desc": "Faza bez napięcia albo z poborem spadającym do zera, choć zwykle coś pobiera (np. po zadziałaniu różnicówki lub bezpiecznika).",
               "fields": [{"k": "phases", "label": "Fazy", "kind": "objects", "sub": [
                   {"k": "name", "label": "Nazwa", "kind": "text"}, {"k": "power", "label": "Moc czynna (W)", "kind": "entity"},
                   {"k": "voltage", "label": "Napięcie (V)", "kind": "entity"}]},
                   n("zero_w", "Zanik poboru = poniżej (W)", 0, 50), n("min_base_w", "Zwykły pobór powyżej (W)", 0, 500, "Fazy, na których zwykle nic nie pobiera, nie alarmują."),
                   n("volt_min", "Brak napięcia = poniżej (V)", 0, 230), n("minutes", "Trwa dłużej niż (min)", 1, 120), IGNORE]},
    "metric": {"label": "Infrastruktura (CPU, RAM, temperatury...)", "desc": "Progi i wykrywanie nietypowych wartości względem ostatniego tygodnia.",
               "fields": [{"k": "metrics", "label": "Wskaźniki", "kind": "objects", "sub": [
                   {"k": "entity", "label": "Encja", "kind": "entity"}, {"k": "name", "label": "Nazwa", "kind": "text"},
                   {"k": "max", "label": "Maks.", "kind": "number", "min": -1000, "max": 100000, "opt": True},
                   {"k": "min", "label": "Min.", "kind": "number", "min": -1000, "max": 100000, "opt": True},
                   {"k": "anomaly", "label": "Wykrywaj anomalie", "kind": "bool"}]},
                   n("minutes", "Poza normą dłużej niż (min)", 1, 1440), n("sigma", "Czułość anomalii (im więcej, tym mniej alarmów)", 2, 20), IGNORE]},
}


def rooms():
    return [{"entity": f"sensor.temperatura_{k}", "name": nm} for k, nm in
            (("salon", "Salon"), ("lazienka", "Łazienka"), ("kasi", "Pokój Kasi"), ("sypialnia", "Sypialnia"), ("pokoj_tomka", "Pokój Tomka"))]


def metric(entity, name, mx=None, mn=None, anomaly=True):
    return {"entity": entity, "name": name, "max": mx, "min": mn, "anomaly": anomaly}


DEFAULT = {
    "settings": {"targets": [], "quiet_from": "23:00", "quiet_to": "07:00", "digest_time": "08:00", "renotify_hours": 12,
                 "notify_resolved": False, "persistent": False, "batch_minutes": 3, "routes": {}},
    "rules": [
        {"id": "offline", "type": "offline", "name": "Urządzenia niedostępne", "enabled": True, "severity": "warn",
         "params": {"minutes": 30, "domains": ["light", "switch", "fan", "climate", "cover", "lock", "alarm_control_panel"], "watch": [],
                    "ignore": ["*kamera*", "*lsc_smart*", "*jacuzzi*", "*zbiornikwodny*", "*unifi_network*", "light.ap_*", "light.switch_*", "*_led_indicator", "*satel*"]}},
        {"id": "battery", "type": "battery", "name": "Baterie", "enabled": True, "severity": "warn",
         "params": {"threshold": 20, "gone_hours": 24, "ignore": ["sensor.riderx_*", "sensor.xiaomi15_*", "sensor.ups_*"]}},
        {"id": "stale", "type": "stale", "name": "Termostaty nie raportują", "enabled": True, "severity": "warn",
         "params": {"entities": [r["entity"] for r in rooms()], "hours": 6, "ignore": [],
                    "sources": [{"entity": f"sensor.temperatura_{k}", "source": f"climate.{c}"} for k, c in (("salon", "salon"), ("lazienka", "regulator_lazienka"), ("kasi", "pokoj_kasi"), ("sypialnia", "regulator_sypialnia"), ("pokoj_tomka", "pokoj_tomka"))]}},
        {"id": "trv_problem", "type": "problem", "name": "Błędy głowic i termostatów", "enabled": True, "severity": "warn",
         "params": {"minutes": 5, "hold_minutes": 180, "ignore": []}},
        {"id": "cold", "type": "cold_room", "name": "Zimno w pokojach", "enabled": True, "severity": "warn",
         "params": {"rooms": rooms(), "min_temp": 21.5, "floor_minutes": 90, "mult": 1.5, "from_hour": 0, "to_hour": 24, "ignore": []}},
        {"id": "light_day", "type": "light_day", "name": "Światła w dzień", "enabled": True, "severity": "warn",
         "params": {"entities": ["light.swiatlo_taras"], "sun_elevation": 3, "on_minutes": 10, "ttl_minutes": 180, "ignore": []}},
        {"id": "light_long", "type": "light_long", "name": "Zbyt długo włączone światła", "enabled": True, "severity": "warn",
         "params": {"entities": ["light.swiatlo_wc", "light.swiatlo_korytarz", "light.swiatlo_klatka", "light.swiatlo_taras", "light.swiatlo_garaz"],
                    "floor_minutes": 20, "mult": 2, "cap_minutes": 240,
                    "auto_off": ["light.swiatlo_wc", "light.swiatlo_klatka", "light.swiatlo_garaz"], "overrides": [], "night_from": 0, "night_to": 5, "night_limits": [{"entity": "light.swiatlo_garaz", "minutes": 10}], "ignore": []}},
        {"id": "frigate", "type": "expected", "name": "Powiadomienia Frigate", "enabled": True, "severity": "warn",
         "params": {"entities": ["automation.frigate_notifications_test_all", "automation.nowa_automatyzacja"], "expected": "on", "minutes": 10, "ignore": []}},
        {"id": "ups", "type": "expected", "name": "Zasilanie z sieci (UPS)", "enabled": True, "severity": "critical",
         "params": {"entities": ["binary_sensor.ups_na_baterii"], "expected": "off", "minutes": 1, "ignore": []}},
        {"id": "phases", "type": "phases", "name": "Zanik prądu na fazie", "enabled": True, "severity": "critical",
         "params": {"zero_w": 1.5, "min_base_w": 3, "volt_min": 180, "minutes": 3, "ignore": [], "phases": [
             {"name": "Faza 1", "power": "sensor.zamel_mew_01_electricity_meter_power_active_phase_1", "voltage": "sensor.zamel_mew_01_electricity_meter_voltage_phase_1"},
             {"name": "Faza 2", "power": "sensor.zamel_mew_01_electricity_meter_power_active_phase_2", "voltage": "sensor.zamel_mew_01_electricity_meter_voltage_phase_2"},
             {"name": "Faza 3", "power": "sensor.zamel_mew_01_electricity_meter_power_active_phase_3", "voltage": "sensor.zamel_mew_01_electricity_meter_voltage_phase_3"}]}},
        {"id": "infra", "type": "metric", "name": "Infrastruktura", "enabled": True, "severity": "warn",
         "params": {"minutes": 20, "sigma": 6, "ignore": [], "metrics": [
             metric("sensor.node_proxmox_cpu_used", "Proxmox CPU", 90), metric("sensor.node_proxmox_memory_used_percentage", "Proxmox RAM", 95),
             metric("sensor.node_proxmox_disk_used_percentage", "Proxmox dysk", 85), metric("sensor.disk_proxmox_adata_su650ns38_temperature", "Dysk Proxmox temp.", 60),
             metric("sensor.disk_proxmox_adata_su650ns38_life_left", "Dysk Proxmox żywotność", None, 20, False),
             metric("sensor.homecloud_wykorzystanie_procesora_lacznie", "Synology CPU", 90), metric("sensor.homecloud_uzycie_pamieci_rzeczywiste", "Synology RAM", 90),
             metric("sensor.homecloud_temperatura", "Synology temperatura", 65), metric("sensor.homecloud_volume_1_zuzyta_objetosc", "Synology wolumen", 90, None, False),
             metric("sensor.starlink_ping", "Starlink ping", 150), metric("sensor.ups_obciazenie", "UPS obciążenie", 80)]}},
    ],
}


def default():
    return copy.deepcopy(DEFAULT)


def _num(v, lo, hi, opt=False):
    if v in (None, "") and opt:
        return None
    x = float(v)
    if x != x:
        raise ValueError("nan")
    x = max(lo, min(hi, x))
    return int(x) if x == int(x) else x


def _clean_field(f, v):
    kind = f["kind"]
    if kind == "number":
        return _num(v, f["min"], f["max"], f.get("opt", False))
    if kind == "bool":
        return bool(v)
    if kind == "text":
        return str(v)[:120]
    if kind == "entity":
        s = str(v).strip()[:120]
        if not PATTERN.match(s):
            raise ValueError("encja")
        return s
    if kind == "list":
        out = []
        for x in v or []:
            s = str(x).strip()
            if PATTERN.match(s) and s not in out:
                out.append(s)
        return out[:200]
    if kind == "objects":
        out = []
        for row in (v or [])[:100]:
            try:
                out.append({s["k"]: _clean_field(s, row.get(s["k"])) for s in f["sub"]})
            except (ValueError, TypeError, AttributeError):
                continue
        return out
    raise ValueError(kind)


def hhmm(v, fallback):
    return v if isinstance(v, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else fallback


def clean(cfg):
    """Przepuszcza tylko znane pola o poprawnych typach; reszta jest odrzucana."""
    out = default()
    s = (cfg or {}).get("settings") or {}
    st = out["settings"]
    st["targets"] = [str(x)[:80] for x in (s.get("targets") or []) if re.fullmatch(r"notify\.[a-z0-9_]{1,60}", str(x))][:10]
    st["quiet_from"], st["quiet_to"] = hhmm(s.get("quiet_from"), "23:00"), hhmm(s.get("quiet_to"), "07:00")
    st["digest_time"] = hhmm(s.get("digest_time"), "08:00")
    st["renotify_hours"] = _num(s.get("renotify_hours", 12), 0, 720)
    st["notify_resolved"], st["persistent"] = bool(s.get("notify_resolved")), bool(s.get("persistent"))
    st["batch_minutes"] = _num(s.get("batch_minutes", 3), 0, 60)
    for t, r in (s.get("routes") or {}).items():
        if t in st["targets"] and isinstance(r, dict):
            st["routes"][t] = {"sev": [x for x in SEVERITIES if x in (r.get("sev") if r.get("sev") is not None else SEVERITIES)],
                               "off_rules": sorted({re.sub(r"[^a-z0-9_]", "", str(x).lower())[:40] for x in (r.get("off_rules") or [])} - {""})[:100]}
    rules, seen = [], set()
    for r in (cfg or {}).get("rules") or []:
        try:
            t = TYPES[r["type"]]
            rid = re.sub(r"[^a-z0-9_]", "", str(r.get("id", "")).lower())[:40]
            if not rid or rid in seen:
                raise ValueError("id")
            seen.add(rid)
            params = {}
            for f in t["fields"]:
                params[f["k"]] = _clean_field(f, (r.get("params") or {}).get(f["k"]))
            if "ignore" not in params:
                params["ignore"] = []
            if r["type"] == "stale" and "sources" not in (r.get("params") or {}):    # starsze konfiguracje nie mają mapowania czujnik -> termostat
                params["sources"] = [dict(x) for x in next((d["params"].get("sources", []) for d in DEFAULT["rules"] if d["type"] == "stale"), [])]
            rules.append({"id": rid, "type": r["type"], "name": str(r.get("name", t["label"]))[:80] or t["label"],
                          "enabled": bool(r.get("enabled")), "severity": r.get("severity") if r.get("severity") in SEVERITIES else "warn", "params": params})
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    if not any(r["type"] == "problem" for r in rules):           # reguła dodana w 1.6.0 - starsze konfiguracje dostają ją raz (można wyłączyć)
        rules.append(copy.deepcopy(next(d for d in DEFAULT["rules"] if d["type"] == "problem")))
    out["rules"] = rules
    return out
