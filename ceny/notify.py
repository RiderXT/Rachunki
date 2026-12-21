"""Powiadomienia przez Home Assistant (aplikacja mobilna)."""
import json
import os
import urllib.request

API = "http://supervisor/core/api/"
URL = "/dashboard-ceny/ceny"


def _call(path, body=None):
    request = urllib.request.Request(
        API + path, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def services():
    """Dostępne usługi powiadomień na telefon."""
    try:
        for domain in _call("services"):
            if domain["domain"] == "notify":
                return sorted(s for s in domain["services"] if s.startswith("mobile_app_"))
    except (OSError, ValueError) as e:
        print(f"Nie pobrano listy telefonów: {e}")
    return []


def send(service, text, title="Ceny karmy"):
    if not service or not service.replace("_", "").isalnum():
        raise ValueError("Wybierz telefon w ustawieniach.")
    try:
        _call(f"services/notify/{service}", {"title": title, "message": text,
                                            "data": {"url": URL, "clickAction": URL}})
    except (OSError, ValueError) as e:
        raise ValueError(f"Home Assistant nie przyjął powiadomienia: {e}")
