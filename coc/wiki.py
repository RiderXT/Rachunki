"""Odświeżanie kosztów i czasów budynków ze stron wiki (Fandom) - nadpisuje bazę ClashKing, gdy jest nowsza.

Strona budynku ma tabelę poziomów (Level / Cost / Build Time / Town Hall Level Required)
oraz, dla obron na maksymalnym poziomie, tabelę Supercharge (Charge Level / Cost / Build Time / ...).
Wynik trafia do tabeli docs pod kluczem "wiki:<id budynku>"; status całego odświeżenia pod "wikistatus"."""
import json
import re
import time
import urllib.parse
import urllib.request
from html.parser import HTMLParser

BASE = "https://clashofclans.fandom.com/wiki/"
UA = "Mozilla/5.0 (compatible; CoCStatsAddon/1.0; +https://github.com/RiderXT/Rachunki)"
INTERVAL = 7 * 86400


class Tables(HTMLParser):
    """Zbiera tabele jako listy wierszy z tekstem komórek oraz ostatni nagłówek przed tabelą."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.heading, self._h = [], "", None
        self._stack, self._row, self._cell, self._skip = [], None, None, 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in ("h2", "h3", "h4"):
            self._h = []
        elif tag == "table":
            self._stack.append(dict(rows=[], heading=self.heading))
        elif tag == "tr" and self._stack:
            self._row = []
        elif tag in ("td", "th") and self._stack and self._row is not None:
            self._cell = []
        elif tag == "br" and self._cell is not None:
            self._cell.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in ("h2", "h3", "h4") and self._h is not None:
            self.heading = " ".join("".join(self._h).split())
            self._h = None
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None and self._stack:
            if self._row:
                self._stack[-1]["rows"].append(self._row)
            self._row = None
        elif tag == "table" and self._stack:
            self.tables.append(self._stack.pop())

    def handle_data(self, data):
        if self._skip:
            return
        if self._cell is not None:
            self._cell.append(data)
        elif self._h is not None:
            self._h.append(data)


def num(text):
    """'15,500,000' -> 15500000; '4.4M' -> 4400000; '176K' -> 176000."""
    t = text.replace(",", "").replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([KkMm]?)", t)
    if not m:
        return None
    return int(round(float(m.group(1)) * {"": 1, "k": 1e3, "m": 1e6}[m.group(2).lower()]))


def secs(text):
    """'8d 12h' -> sekundy; obsługuje w/d/h/m/s."""
    parts = re.findall(r"(\d+)\s*([wdhms])", text.lower())
    if not parts or re.sub(r"(\d+)\s*([wdhms])|\s", "", text.lower()):
        return None
    mult = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * mult[u] for n, u in parts)


def _table(rows, first):
    """Tabela -> [(poziom, koszt, czas_s, ratusz)] albo None, gdy to nie ta tabela."""
    hdr = [h.lower() for h in rows[0]]
    if not hdr or first not in hdr[0]:
        return None
    ci = next((i for i, h in enumerate(hdr) if "cost" in h), None)
    ti = next((i for i, h in enumerate(hdr) if "time" in h), None)
    hi = next((i for i, h in enumerate(hdr) if "town hall" in h), None)
    if ci is None or ti is None:
        return None
    out = []
    for r in rows[1:]:
        if len(r) <= max(ci, ti):
            continue
        lv, c, t = num(r[0]), num(r[ci]) if r[ci] not in ("", "-", "—") else 0, secs(r[ti]) if r[ti] not in ("", "-", "—") else 0
        th = num(r[hi]) if hi is not None and len(r) > hi else None
        if lv is None or c is None or t is None:
            return None
        out.append((lv, c, t, th))
    return out


def parse(html):
    """Zwraca dict(levels=[...], sc=[...] lub None). Wyjątek ValueError, gdy układ strony jest inny."""
    p = Tables()
    p.feed(html)
    levels = sc = None
    for t in p.tables:
        if not t["rows"]:
            continue
        if sc is None and "charge" in t["rows"][0][0].lower():
            sc = _table(t["rows"], "charge")
        elif levels is None:
            levels = _table(t["rows"], "level")
    if not levels:
        raise ValueError("brak tabeli poziomów")
    check(levels)
    if sc:
        check(sc, sc=True)
    return dict(levels=levels, sc=sc)


def check(rows, sc=False):
    """Prosta kontrola sensowności: kolejne poziomy od 1, rosnące wymagania, koszty dodatnie od poziomu 2."""
    if [r[0] for r in rows] != list(range(1, len(rows) + 1)):
        raise ValueError("poziomy nie są kolejne")
    ths = [r[3] for r in rows if r[3] is not None]
    if ths != sorted(ths):
        raise ValueError("wymagany ratusz maleje")
    if any(r[1] <= 0 for r in (rows if sc else rows[1:])):
        raise ValueError("koszt zerowy")


def to_overlay(p, base_spec, sc_old):
    """Dane w formacie gamedata (koszt/czas liczone do poziomu i+2) i supercharge.json."""
    lv = p["levels"]
    out = dict(req=[r[3] for r in lv], cost=[r[1] for r in lv[1:]], time=[r[2] for r in lv[1:]])
    if p["sc"]:
        out["sc"] = dict(req=p["sc"][0][3] or 0, lv=[[r[1], r[2]] for r in p["sc"]])
    return out


def diff(over, spec, sc_old):
    """Liczba pozycji (poziomów), które różnią się od bazy ClashKing."""
    n = sum(1 for a, b in zip(over["cost"], spec[5]) if a != b) + sum(1 for a, b in zip(over["time"], spec[6]) if a != b)
    n += abs(len(over["cost"]) - len(spec[5]))
    if over.get("sc") and sc_old:
        n += sum(1 for a, b in zip(over["sc"]["lv"], sc_old["lv"]) if list(a) != list(b))
    return n


def fetch(name):
    """Oficjalne API MediaWiki (HTML strony po przetworzeniu), z nagłówkiem identyfikującym dodatek."""
    q = urllib.parse.quote(name.replace(" ", "_"), safe="_-'()")
    url = ("https://clashofclans.fandom.com/api.php?action=parse&format=json&formatversion=2&prop=text&redirects=1&page="
           + q)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.loads(r.read().decode("utf-8", "replace"))["parse"]["text"]


def refresh(c, G, SC, put, get, delay=1.5):
    """Pobiera strony obron, zapisuje wyniki i status. put(c, key, obj) / get(c, key) z collector.py."""
    status = dict(ts=int(time.time()), ok=[], fail={}, diffs={})
    for bid, spec in G["b"].items():
        if spec[1] != "home" or spec[2] != "Defense":
            continue
        name = spec[0]
        try:
            over = to_overlay(parse(fetch(name)), spec, SC["sc"].get(bid))
            if len(over["cost"]) < len(spec[5]):
                raise ValueError("wiki ma mniej poziomów niż baza")
            put(c, "wiki:" + bid, over)
            status["ok"].append(name)
            d = diff(over, spec, SC["sc"].get(bid))
            if d:
                status["diffs"][name] = d
        except Exception as e:
            status["fail"][name] = "API: " + str(e)[:100]
        time.sleep(delay)
    put(c, "wikistatus", status)
    return status
