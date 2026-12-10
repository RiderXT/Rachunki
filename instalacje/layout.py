"""Opis ekranów: które encje Home Assistanta pokazuje aplikacja Instalacje i jakie akcje wolno wykonać."""
BL, OR, GN, RD, PU, PK = "#4f7cff", "#ffb020", "#2bb3a3", "#ff5252", "#8b6cf0", "#c94f9a"
BAD = ["unavailable", "unknown"]


def t(label, entity, icon, color, on="", off=""):
    """Kafelek z jedną wartością; on/off zamieniają stan czujnika binarnego na tekst."""
    return {"label": label, "entity": entity, "icon": icon, "color": color, "on": on, "off": off}


ROOMS = [("salon", "Salon", "sofa"), ("lazienka", "Łazienka", "temperature"), ("pokoj_kasi", "Pokój Kasi", "home"),
         ("sypialnia", "Sypialnia", "home"), ("pokoj_tomka", "Pokój Tomka", "server")]
TEMP = {"salon": "sensor.temperatura_salon", "lazienka": "sensor.temperatura_lazienka", "pokoj_kasi": "sensor.temperatura_kasi",
        "sypialnia": "sensor.temperatura_sypialnia", "pokoj_tomka": "sensor.temperatura_pokoj_tomka"}
HEAT = {"salon": "sensor.ogrzewanie_dzisiaj_salon", "lazienka": "sensor.ogrzewanie_dzisiaj_lazienka",
        "pokoj_kasi": "sensor.ogrzewanie_dzisiaj_pokoj_kasi", "sypialnia": "sensor.ogrzewanie_dzisiaj_sypialnia",
        "pokoj_tomka": "sensor.ogrzewanie_dzisiaj_pokoj_tomka"}
ZONES = [("linia_kropkujaca", "Linia kropkująca"), ("ogrod_lewo", "Ogród - lewo"), ("ogrod_prawo", "Ogród - prawo"),
         ("wzdluz_domu", "Wzdłuż domu"), ("wzdluz_plotu", "Wzdłuż płotu")]
LIGHTS = [("sensor.swiatlo_taras_moc_power", "Taras"), ("sensor.swiatlo_klatka_moc_power", "Klatka"),
          ("sensor.swiatlo_korytarz_moc_power", "Korytarz"), ("sensor.swiatlo_wc_moc_power", "WC"),
          ("sensor.swiatlo_ogrod_moc_power", "Ogród"), ("sensor.szafa_rack_ledy_moc_power", "Szafa rack"),
          ("sensor.ledy_moc_power", "Ledy")]
LCOL = [OR, "#ffc107", GN, BL, PU, "#3f51b5", PK]
ROOMCOL = [BL, GN, PK, PU, OR]

DEVICES = [
    {"id": "ogrzewanie", "title": "Ogrzewanie", "icon": "flame", "color": OR,
     "health": {"entity": "sensor.rachunki_gaz_miesiac_zl", "bad": BAD, "ok": None, "fail": "Brak danych"},
     "summary": [("sensor.rachunki_gaz_miesiac_zl", "Gaz w miesiącu"), ("sensor.rachunki_gaz_dzisiaj_zl", "Dziś"),
                 ("sensor.rachunki_gaz_prognoza_miesiaca_zl", "Prognoza"), ("sensor.temperatura_salon", "Salon")],
     "tiles": [t("Dziś", "sensor.rachunki_gaz_dzisiaj_zl", "flame", OR), t("Dziś (kWh)", "sensor.rachunki_gaz_dzisiaj_kwh", "gauge", BL),
               t("Miesiąc (kWh)", "sensor.rachunki_gaz_miesiac_kwh", "gauge", GN), t("Prognoza", "sensor.rachunki_gaz_prognoza_miesiaca_zl", "wave", PU),
               t("Od faktury", "sensor.rachunki_gaz_od_faktury_zl", "info", PK), t("Cena", "sensor.rachunki_gaz_cena_kwh", "bolt", RD)],
     "sections": [
         {"title": "Gaz według pokoi · miesiąc", "tiles": [t(n, f"sensor.rachunki_gaz_{k}_miesiac_zl", i, ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS[:4])]},
         {"title": "Temperatury", "tiles": [t(n, TEMP[k], "temperature", ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS)]},
         {"title": "Ogrzewanie dziś", "tiles": [t(n, HEAT[k], "clock", ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS)]}],
     "charts": [{"title": "Gaz na dobę (kWh)", "hours": 168, "series": [("sensor.rachunki_gaz_dzisiaj_kwh", "kWh", OR)]},
                {"title": "Temperatury", "hours": 48, "series": [(TEMP[k], n, ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS)]}],
     "buttons": []},
    {"id": "energia", "title": "Energia", "icon": "bolt", "color": BL,
     "health": {"entity": "sensor.f1_f2_f3_moc", "bad": BAD, "ok": None, "fail": "Brak danych"},
     "summary": [("sensor.f1_f2_f3_moc", "Moc"), ("sensor.energia_dzienna", "Dziś"),
                 ("sensor.energia_miesieczna", "Miesiąc"), ("sensor.energia_roczna", "Rok")],
     "tiles": [t("Moc", "sensor.f1_f2_f3_moc", "bolt", BL), t("Dziś", "sensor.energia_dzienna", "gauge", OR),
               t("Miesiąc", "sensor.energia_miesieczna", "gauge", GN), t("Rok", "sensor.energia_roczna", "gauge", PU)],
     "sections": [
         {"title": "Oświetlenie", "tiles": [t("Włączone", "sensor.lights_on", "bulb", OR)] + [t(n, e, "bulb", LCOL[j]) for j, (e, n) in enumerate(LIGHTS)]},
         {"title": "Jacuzzi", "tiles": [t("Grzanie", "sensor.jacuzzi_grzanie_power", "flame", RD), t("Filtr", "sensor.jacuzzi_filtr_power", "droplet", BL)]},
         {"title": "Gniazdka", "tiles": [t("Kasi", "sensor.gniazdko_kasi_power", "plug", PK), t("Wentylator", "sensor.gniazdko_wc_power", "plug", BL),
                                         t("Pralka", "sensor.gniazdko_lazienka_power", "plug", GN)]}],
     "charts": [{"title": "Moc całego domu", "hours": 48, "series": [("sensor.f1_f2_f3_moc", "Moc W", BL)]},
                {"title": "Gniazdka", "hours": 48, "series": [("sensor.gniazdko_kasi_power", "Kasi", PK), ("sensor.gniazdko_wc_power", "Wentylator", BL),
                                                              ("sensor.gniazdko_lazienka_power", "Pralka", GN)]}],
     "buttons": []},
    {"id": "nawodnienie", "title": "Nawodnienie", "icon": "droplet", "color": GN,
     "health": {"entity": "binary_sensor.sterownik_nawadniania_lacznosc", "bad": BAD + ["off"], "ok": "Sterownik online", "fail": "Sterownik offline"},
     "summary": [("sensor.sterownik_nawadniania_daily_active_watering_time", "Czas dziś")] +
                [(f"binary_sensor.{k}_watering", n, "Podlewa", "Stop") for k, n in ZONES],
     "tiles": [t("Łączność", "binary_sensor.sterownik_nawadniania_lacznosc", "wave", GN, "Online", "Offline"),
               t("Czas dziś", "sensor.sterownik_nawadniania_daily_active_watering_time", "clock", BL)],
     "sections": [{"title": n, "tiles": [t("Status", f"binary_sensor.{k}_watering", "droplet", GN, "Podlewa", "Stop"),
                                         t("Pozostało", f"sensor.{k}_remaining_watering_time", "clock", OR),
                                         t("Następny cykl", f"sensor.{k}_next_cycle", "refresh", BL),
                                         t("Czas dzienny", f"sensor.{k}_daily_active_watering_time", "gauge", PU)]} for k, n in ZONES],
     "charts": [],
     "buttons": [],
     "toggles_title": "Tryby stref",
     "toggles": [x for k, n in ZONES for x in (
         {"entity": f"switch.{k}_automatic_watering", "label": f"{n} · automatyczne"},
         {"entity": f"switch.{k}_manual_watering", "label": f"{n} · ręczne"})]},
]


def entities():
    """Wszystkie encje, które aplikacja wolno czyta."""
    out = set()
    for d in DEVICES:
        out.add(d["health"]["entity"])
        out.update(s[0] for s in d["summary"])
        out.update(x["entity"] for x in d["tiles"])
        for s in d.get("sections", []):
            out.update(x["entity"] for x in s["tiles"])
        for c in d["charts"]:
            out.update(e for e, _, _ in c["series"])
        out.update(b["entity"] for b in d["buttons"])
        out.update(b["entity"] for b in d.get("toggles", []))
    return sorted(out)


def public():
    """Opis ekranów dla przeglądarki."""
    return DEVICES
