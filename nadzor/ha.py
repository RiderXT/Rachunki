"""Cienka warstwa nad API Home Assistanta (tylko biblioteka standardowa). Zamiast wyjątków zwraca None."""
import json
import os
import urllib.request
from datetime import datetime, timezone

API = os.environ.get("HA_API_URL", "http://supervisor/core/api/")


def _req(path, body=None, raw=False, timeout=30):
    req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                                                      "Content-Type": "application/json"},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
        if raw:
            return data.decode("utf-8", "replace")
        return json.loads(data) if data else {}
    except (OSError, ValueError):
        return None


def ts(value):
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def states():
    rows = _req("states")
    if rows is None:
        return None
    out = {}
    for r in rows:
        try:
            out[r["entity_id"]] = {"state": r["state"], "attr": r.get("attributes") or {},
                                   "changed": ts(r.get("last_changed")), "updated": ts(r.get("last_updated")), "reported": ts(r.get("last_reported") or r.get("last_updated"))}
        except KeyError:
            continue
    return out


def iso(d):
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S") + "+00:00"


def history(entity, start, end):
    """[(czas jako timestamp, stan)] dla jednej encji; puste, gdy HA nic nie zwróci."""
    raw = _req(f"history/period/{iso(start)}?filter_entity_id={entity}&end_time={iso(end).replace('+', '%2B')}"
               "&minimal_response&no_attributes&significant_changes_only=0", timeout=60)
    out = []
    for rows in raw or []:
        for r in rows:
            when = ts(r.get("last_changed") or r.get("last_updated"))
            if when is not None and "state" in r:
                out.append((when.timestamp(), r["state"]))
    return out


def logbook(entity, start, end):
    return _req(f"logbook/{iso(start)}?entity={entity}&end_time={iso(end).replace('+', '%2B')}") or []


def template(text):
    return _req("template", {"template": text}, raw=True)


def service(domain, name, data):
    return _req(f"services/{domain}/{name}", data) is not None


def config():
    return _req("config") or {}


def services(domain):
    rows = _req("services") or []
    for r in rows:
        if r.get("domain") == domain:
            return sorted(r.get("services", {}))
    return []
