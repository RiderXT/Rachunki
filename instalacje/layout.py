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
HEADS = [("Salon", [("Termostat", "binary_sensor.salon_salon_problem")]),
         ("Łazienka", [("Regulator", "binary_sensor.lazienka_regulator_lazienka_problem")]),
         ("Pokój Kasi", [("Termostat", "binary_sensor.pokoj_kasi_pokoj_kasi_problem"), ("Głowica grzejnika", "binary_sensor.grzejnik_kasi_problem")]),
         ("Sypialnia", [("Regulator", "binary_sensor.sypialnia_regulator_sypialnia_problem"), ("Głowica pod oknem", "binary_sensor.grzejnik_sypialnia_pod_oknem_problem"),
                        ("Głowica przy drzwiach", "binary_sensor.grzejnik_sypialnia_przy_drzwia_problem")]),
         ("Pokój Tomka", [("Termostat", "binary_sensor.pokoj_tomka_pokoj_tomka_problem"), ("Głowica pod oknem", "binary_sensor.pokoj_tomka_pod_oknem_problem"),
                          ("Głowica przy drzwiach", "binary_sensor.pokoj_tomka_przy_drzwiach_problem")]),
         ("Listwa", [("Listwa KL08RF", "binary_sensor.listwa_kl08rf_problem")])]

ZONES = [("linia_kropkujaca", "Linia kropkująca"), ("ogrod_lewo", "Ogród - lewo"), ("ogrod_prawo", "Ogród - prawo"),
         ("wzdluz_domu", "Wzdłuż domu"), ("wzdluz_plotu", "Wzdłuż płotu")]
LIGHTS = [("sensor.swiatlo_taras_moc_power", "Taras"), ("sensor.swiatlo_klatka_moc_power", "Klatka"),
          ("sensor.swiatlo_korytarz_moc_power", "Korytarz"), ("sensor.swiatlo_wc_moc_power", "WC"),
          ("sensor.swiatlo_ogrod_moc_power", "Ogród"), ("sensor.szafa_rack_ledy_moc_power", "Szafa rack"),
          ("sensor.ledy_moc_power", "Ledy")]
LCOL = [OR, "#ffc107", GN, BL, PU, "#3f51b5", PK]
ROOMCOL = [BL, GN, PK, PU, OR]

ROOMCHART = [(TEMP[k], n, ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS)]
COMFORT = {"value": 21.5, "label": "komfort 21,5 °C"}
DEVICES_POWER = [(e, n) for e, n in LIGHTS] + [("sensor.jacuzzi_grzanie_power", "Jacuzzi grzanie"), ("sensor.jacuzzi_filtr_power", "Jacuzzi filtr"),
                                               ("sensor.gniazdko_kasi_power", "Gniazdko Kasi"), ("sensor.gniazdko_wc_power", "Wentylator"),
                                               ("sensor.gniazdko_lazienka_power", "Pralka")]
PCOL = [OR, "#ffc107", GN, BL, PU, "#3f51b5", PK, RD, "#00bcd4", "#8bc34a", "#ff7043", "#9e9e9e"]

DEVICES = [
    {"id": "ogrzewanie", "title": "Ogrzewanie", "icon": "flame", "color": OR,
     "health": {"entity": "sensor.temperatura_salon", "bad": BAD, "ok": None, "fail": "Brak danych"},
     # piąty element = próg: temperatura od 21,5 °C jest "ok"
     "summary": [(TEMP[k], n, "", "", 21.5) for k, n, i in ROOMS],
     "tiles": [],
     "sections": [
         {"type": "heads", "title": "Głowice i termostaty", "groups": HEADS},
         {"type": "mini", "title": "Gaz", "cells": [
             ("Dziś", "sensor.rachunki_gaz_dzisiaj_kwh", "sensor.rachunki_gaz_dzisiaj_zl"),
             ("Ten miesiąc", "sensor.rachunki_gaz_miesiac_kwh", "sensor.rachunki_gaz_miesiac_zl"),
             ("Prognoza miesiąca", "sensor.rachunki_gaz_prognoza_miesiaca_zl", None),
             ("Od ostatniej faktury za gaz", "sensor.rachunki_gaz_od_faktury_zl", None),
             ("Cena", "sensor.rachunki_gaz_cena_kwh", None)]},
         {"type": "rows", "title": "Koszt gazu według pokoi · miesiąc", "rows": [(f"sensor.rachunki_gaz_{k}_miesiac_zl", n) for k, n, i in ROOMS[:4]]},
         {"type": "bars", "title": "Ogrzewanie", "modes": ["now", "week"], "labels": {"now": "Dziś", "week": "7 dni"},
          "items": [(HEAT[k], n, ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS)],
          "week": {"title": "Czas ogrzewania na dobę (min)", "hours": 168, "daily": True,
                   "series": [(HEAT[k], n, ROOMCOL[j]) for j, (k, n, i) in enumerate(ROOMS)]}}],
     "charts": [{"title": "Temperatury w pokojach", "hours": 48, "ref": COMFORT, "series": ROOMCHART},
                {"title": "Gaz na dobę (kWh)", "hours": 336, "daily": True, "series": [("sensor.rachunki_gaz_dzisiaj_kwh", "kWh", OR)]}] +
               [{"title": n, "hours": 48, "ref": COMFORT, "series": [(TEMP[k], "Temperatura", ROOMCOL[j])]} for j, (k, n, i) in enumerate(ROOMS)],
     "buttons": []},
    {"id": "energia", "title": "Energia", "icon": "bolt", "color": BL,
     "health": {"entity": "sensor.f1_f2_f3_moc", "bad": BAD, "ok": None, "fail": "Brak danych"},
     "summary": [("sensor.f1_f2_f3_moc", "Moc"), ("sensor.energia_dzienna", "Dziś"),
                 ("sensor.energia_miesieczna", "Miesiąc"), ("sensor.energia_roczna", "Rok")],
     "tiles": [t("Moc", "sensor.f1_f2_f3_moc", "bolt", BL), t("Dziś", "sensor.energia_dzienna", "gauge", OR),
               t("Miesiąc", "sensor.energia_miesieczna", "gauge", GN), t("Rok", "sensor.energia_roczna", "gauge", PU)],
     "sections": [
         {"type": "bars", "title": "Pobór urządzeń", "sort": True, "modes": ["now", "avg", "peak"],
          "labels": {"now": "Teraz", "avg": "Średnio 24 h", "peak": "Szczyt 24 h"}, "items": [(e, n, PCOL[j]) for j, (e, n) in enumerate(DEVICES_POWER)]},
         {"type": "rows", "title": "Oświetlenie", "rows": [("sensor.lights_on", "Włączone światła")]}],
     "charts": [{"title": "Moc całego domu", "hours": 48, "series": [("sensor.f1_f2_f3_moc", "Moc", BL)]},
                ],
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
     "charts": [{"title": "Sterownik · czas pracy na dobę (min)", "hours": 168, "daily": True,
                 "series": [("sensor.sterownik_nawadniania_daily_active_watering_time", "Sterownik", GN)]},
                {"title": "Strefy · czas pracy na dobę (min)", "hours": 168, "daily": True,
                 "series": [(f"sensor.{k}_daily_active_watering_time", n, [BL, GN, OR, PU, PK][j]) for j, (k, n) in enumerate(ZONES)]}],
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
            out.update(x["entity"] for x in s.get("tiles", []))
            out.update(x[0] for x in s.get("rows", []) + s.get("items", []))
            out.update(e for _, g in s.get("groups", []) for _, e in g)
            out.update(e for e, *_ in s.get("week", {}).get("series", []))
            for c in s.get("cells", []):
                out.update(e for e in c[1:] if e)
        for c in d["charts"]:
            out.update(e for e, _, _ in c["series"])
        out.update(b["entity"] for b in d["buttons"])
        out.update(b["entity"] for b in d.get("toggles", []))
    return sorted(out)


def public():
    """Opis ekranów dla przeglądarki."""
    return DEVICES
