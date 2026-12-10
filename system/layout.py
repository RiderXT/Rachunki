"""Opis ekranów: które encje Home Assistanta pokazuje aplikacja i jakie akcje wolno wykonać."""
BL, OR, GN, RD, PU = "#4f7cff", "#ffb020", "#2bb3a3", "#ff5252", "#8b6cf0"
BAD = ["unavailable", "unknown"]


def t(label, entity, icon, color, on="", off=""):
    """Kafelek z jedną wartością; on/off zamieniają stan czujnika binarnego na tekst."""
    return {"label": label, "entity": entity, "icon": icon, "color": color, "on": on, "off": off}


DEVICES = [
    {"id": "starlink", "title": "Starlink", "icon": "satellite", "color": BL,
     "health": {"entity": "binary_sensor.starlink_lacznosc", "bad": BAD + ["off"], "ok": "Połączony", "fail": "Brak łączności"},
     "summary": [("sensor.starlink_ping", "Ping"), ("sensor.starlink_downlink_throughput", "Pobieranie")],
     "tiles": [t("Ping", "sensor.starlink_ping", "gauge", BL), t("Pobieranie", "sensor.starlink_downlink_throughput", "download", GN),
               t("Wysyłanie", "sensor.starlink_uplink_throughput", "upload", OR), t("Utracone pakiety", "sensor.starlink_ping_drop_rate", "wifi-off", RD)],
     "sections": [
         {"title": "Zużycie danych", "tiles": [t("Pobrano", "sensor.starlink_download", "download", GN), t("Wysłano", "sensor.starlink_upload", "upload", OR),
                                              t("Moc", "sensor.starlink_moc", "bolt", PU)]},
         {"title": "Stan anteny", "tiles": [t("Zasłonięta", "binary_sensor.starlink_obstructed", "eye-off", BL, "Tak", "Nie"),
                                           t("Przegrzanie", "binary_sensor.starlink_thermal_throttle", "temperature", OR, "Tak", "Nie"),
                                           t("Silniki", "binary_sensor.starlink_motors_stuck", "settings", PU, "Blokada", "OK"),
                                           t("Grzanie", "binary_sensor.starlink_heating", "flame", RD, "Tak", "Nie")]}],
     "charts": [{"title": "Ping i utrata pakietów", "hours": 24, "series": [("sensor.starlink_ping", "Ping", BL), ("sensor.starlink_ping_drop_rate", "Utrata", OR)]}],
     "buttons": [{"entity": "button.starlink_uruchom_ponownie", "label": "Uruchom ponownie Starlink", "icon": "refresh",
                  "confirm": "Zrestartować Starlink?"}]},
    {"id": "synology", "title": "Synology", "icon": "server", "color": OR,
     "health": {"entity": "sensor.homecloud_temperatura", "bad": BAD, "ok": "Działa", "fail": "Niedostępny"},
     "summary": [("sensor.homecloud_wykorzystanie_procesora_lacznie", "CPU"), ("sensor.homecloud_uzycie_pamieci_rzeczywiste", "RAM"), ("sensor.homecloud_temperatura", "Temp."), ("sensor.homecloud_volume_1_zuzyta_objetosc", "Dysk")],
     "tiles": [t("CPU", "sensor.homecloud_wykorzystanie_procesora_lacznie", "cpu", OR), t("RAM", "sensor.homecloud_uzycie_pamieci_rzeczywiste", "database", BL),
               t("Temperatura", "sensor.homecloud_temperatura", "temperature", RD)],
     "sections": [
         {"title": "Dyski", "tiles": [t("Dysk 1", "sensor.homecloud_dysk_1_stan", "server", GN), t("Temp. dysku 1", "sensor.homecloud_dysk_1_temperatura", "temperature", RD),
                                    t("Dysk 2", "sensor.homecloud_dysk_2_stan", "server", GN), t("Temp. dysku 2", "sensor.homecloud_dysk_2_temperatura", "temperature", RD)]},
         {"title": "Wolumen", "tiles": [t("Stan", "sensor.homecloud_volume_1_stan", "database", PU), t("Zajęte", "sensor.homecloud_volume_1_zajete_miejsce", "database", OR),
                                       t("Zużycie", "sensor.homecloud_volume_1_zuzyta_objetosc", "gauge", BL)]}],
     "charts": [{"title": "Obciążenie", "hours": 48, "series": [("sensor.homecloud_wykorzystanie_procesora_lacznie", "CPU %", OR), ("sensor.homecloud_uzycie_pamieci_rzeczywiste", "RAM %", BL)]},
                {"title": "Sieć", "hours": 24, "series": [("sensor.homecloud_przepustowosc_pobierania", "Pobieranie", GN), ("sensor.homecloud_przepustowosc_wysylania", "Wysyłanie", OR)]}],
     "buttons": [{"entity": "button.homecloud_reboot", "label": "Restart", "icon": "refresh", "confirm": "Zrestartować HomeCloud (Synology)?"},
                 {"entity": "button.homecloud_shutdown", "label": "Wyłącz", "icon": "power", "confirm": "Wyłączyć HomeCloud (Synology)?"}]},
    {"id": "proxmox", "title": "Proxmox", "icon": "cpu", "color": GN,
     "health": {"entity": "sensor.proxmox_cluster_nodes_online", "bad": BAD + ["0"], "ok": "Węzeł online", "fail": "Węzeł offline"},
     "summary": [("sensor.proxmox_cluster_virtual_machines_running", "Maszyny"), ("sensor.node_proxmox_cpu_used", "CPU"), ("sensor.node_proxmox_memory_used_percentage", "RAM"), ("sensor.node_proxmox_disk_used_percentage", "Dysk")],
     "tiles": [t("CPU", "sensor.node_proxmox_cpu_used", "cpu", OR), t("RAM", "sensor.node_proxmox_memory_used_percentage", "database", BL),
               t("Dysk", "sensor.node_proxmox_disk_used_percentage", "server", PU), t("Maszyny VM", "sensor.node_proxmox_virtual_machines_running", "server", GN)],
     "sections": [
         {"title": "Maszyny wirtualne", "tiles": [t("HAOS", "sensor.qemu_haos_100_status", "home", BL), t("HAOS CPU", "sensor.qemu_haos_100_cpu_used", "cpu", OR),
                                                 t("Docker", "sensor.qemu_docker_101_status", "server", GN), t("Docker CPU", "sensor.qemu_docker_101_cpu_used", "cpu", OR)]},
         {"title": "Dysk (SMART)", "tiles": [t("Żywotność", "sensor.disk_proxmox_adata_su650ns38_life_left", "heart", GN),
                                            t("Temperatura", "sensor.disk_proxmox_adata_su650ns38_temperature", "temperature", RD),
                                            t("Zużycie", "sensor.disk_proxmox_adata_su650ns38_wearout", "gauge", OR)]}],
     "charts": [{"title": "Węzeł", "hours": 48, "series": [("sensor.node_proxmox_cpu_used", "CPU %", OR), ("sensor.node_proxmox_memory_used_percentage", "RAM %", BL)]},
                {"title": "Maszyny", "hours": 48, "series": [("sensor.qemu_haos_100_cpu_used", "HAOS CPU %", BL), ("sensor.qemu_docker_101_cpu_used", "Docker CPU %", GN)]}],
     "buttons": []},
    {"id": "ups", "title": "UPS", "icon": "battery", "color": PU,
     "health": {"entity": "sensor.ups_stan", "bad": BAD, "ok": None, "fail": "Niedostępny"},
     "alert": {"entity": "binary_sensor.ups_na_baterii", "text": "UPS pracuje na baterii", "extra": "sensor.ups_szacowany_czas_na_baterii"},
     "summary": [("sensor.ups_naladowanie_baterii", "Bateria"), ("sensor.ups_obciazenie", "Obciążenie")],
     "tiles": [t("Bateria", "sensor.ups_naladowanie_baterii", "battery", GN), t("Obciążenie", "sensor.ups_obciazenie", "gauge", OR),
               t("Wejście", "sensor.ups_napiecie_wejsciowe", "bolt", BL), t("Wyjście", "sensor.ups_napiecie_wyjsciowe", "bolt", PU)],
     "sections": [{"title": "Szczegóły", "tiles": [t("Częstotliwość", "sensor.ups_input_frequency", "wave", BL), t("Napięcie baterii", "sensor.ups_napiecie_baterii", "battery", GN),
                                                t("Typ", "sensor.ups_typ_zasilacza_ups", "info", PU)]}],
     "charts": [{"title": "Bateria i obciążenie", "hours": 48, "series": [("sensor.ups_naladowanie_baterii", "Bateria %", GN), ("sensor.ups_obciazenie", "Obciążenie %", BL)]}],
     "buttons": [],
     "toggles": [{"entity": "input_boolean.automatyka_ups_synology", "label": "Automatyka UPS → Synology"},
                 {"entity": "automation.ups_wylacz_synology_przy_niskim_poziomie_baterii", "label": "Wyłącz Synology (bateria < 40%)"},
                 {"entity": "automation.ups_wlacz_synology_po_powrocie_zasilania", "label": "Włącz Synology (Wake-on-LAN)"},
                 {"entity": "input_boolean.automatyka_ups_rejestrator", "label": "Automatyka UPS → Rejestrator"},
                 {"entity": "automation.ups_wylacz_rejestrator_przy_niskim_poziomie_baterii", "label": "Wyłącz Rejestrator (bateria < 40%)"}]},
]


def entities():
    """Wszystkie encje, które aplikacja wolno czyta."""
    out = set()
    for d in DEVICES:
        out.add(d["health"]["entity"])
        out.update(e for e, _ in d["summary"])
        out.update(x["entity"] for x in d["tiles"])
        for s in d.get("sections", []):
            out.update(x["entity"] for x in s["tiles"])
        for c in d["charts"]:
            out.update(e for e, _, _ in c["series"])
        out.update(b["entity"] for b in d["buttons"])
        out.update(b["entity"] for b in d.get("toggles", []))
        if d.get("alert"):
            out.update((d["alert"]["entity"], d["alert"]["extra"]))
    return sorted(out)


def public():
    """Opis ekranów dla przeglądarki (bez niczego, co nie jest potrzebne do rysowania)."""
    return DEVICES
