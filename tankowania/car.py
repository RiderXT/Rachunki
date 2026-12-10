"""Przebieg z auta: sensor z Home Assistant (np. z integracji Renault)."""
import threading
import time

import reminders

_cache = {"at": 0.0, "states": []}


def _states():
    if time.time() - _cache["at"] > 60:
        try:
            _cache["states"] = reminders._call("states")
        except (OSError, ValueError) as e:
            print(f"Nie pobrano przebiegu z HA: {e}")
            _cache["states"] = []
        _cache["at"] = time.time()
    return _cache["states"]


def sensors():
    """Sensory w kilometrach; te wyglądające na licznik (przebieg/mileage) na początku."""
    found = []
    for s in _states():
        attrs = s.get("attributes", {})
        if s["entity_id"].startswith("sensor.") and attrs.get("unit_of_measurement") == "km":
            name = attrs.get("friendly_name") or s["entity_id"]
            text = f"{s['entity_id']} {name}".lower()
            found.append({"id": s["entity_id"], "name": name, "state": s["state"],
                          "odometer": "mileage" in text or "przebieg" in text})
    return sorted(found, key=lambda s: (not s["odometer"], s["name"]))


def odometer(choice):
    """Aktualny przebieg albo None. choice: '' = wykryj sam, 'off' = wyłączone, albo id sensora."""
    if choice == "off":
        return None
    found = sensors()
    if choice:
        match = [s for s in found if s["id"] == choice]
    else:                                                # przy kilku autach użytkownik wybiera sam
        match = [s for s in found if s["odometer"]]
    if len(match) != 1:
        return None
    try:
        return int(float(match[0]["state"])) or None
    except ValueError:                                   # unknown / unavailable
        return None


def refresh(choice):
    """Prosi HA o odświeżenie sensora przebiegu (np. po dodaniu tankowania); dwa razy, bo chmura auta bywa spóźniona."""
    if choice == "off":
        return
    found = [s["id"] for s in sensors() if s["id"] == choice] if choice else [s["id"] for s in sensors() if s["odometer"]]
    if len(found) != 1:
        return

    def run():
        for wait in (0, 120):
            time.sleep(wait)
            try:
                reminders._call("services/homeassistant/update_entity", {"entity_id": found[0]})
                _cache["at"] = 0.0
            except (OSError, ValueError) as e:
                print(f"Nie odświeżono przebiegu: {e}")
    threading.Thread(target=run, daemon=True).start()
