"""Pobieranie i odczyt cen ze stron sklepów (na razie zooplus.pl). Tylko biblioteka standardowa.

Uczciwie: jeden spokojny odczyt strony na wariant, własny User-Agent i sprawdzenie robots.txt.
Strony wymagające obejścia zabezpieczeń nie są obsługiwane."""
import gzip
import html
import json
import re
import urllib.error
import urllib.request
import urllib.robotparser
from urllib.parse import urlparse

UA = "CenyKarmy/0.1 (domowy monitor cen; Home Assistant)"
PRICE = re.compile(r"(\d{1,3}(?:[ \u00a0.]\d{3})*|\d+),(\d{2})\s*(?:zł|PLN)", re.I)
PACK = re.compile(r"(\d+)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*(kg|g)\b", re.I)
SINGLE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(kg|g)\b", re.I)
_robots = {}


def to_float(whole, cents):
    return float(re.sub(r"[ \u00a0.]", "", whole) + "." + cents)


def parse_pack(text):
    """Z nazwy typu '12 x 200 g' zwraca (sztuk w paczce, gramów w puszce) albo None."""
    m = PACK.search(text or "")
    if m:
        grams = float(m.group(2).replace(",", "."))
        return int(m.group(1)), int(round(grams * (1000 if m.group(3).lower() == "kg" else 1)))
    m = SINGLE.search(text or "")
    if m:
        grams = float(m.group(1).replace(",", "."))
        return 1, int(round(grams * (1000 if m.group(2).lower() == "kg" else 1)))
    return None


def allowed(url):
    """Czy robots.txt serwisu pozwala na odczyt tej strony. Brak pliku oznacza zgodę."""
    parts = urlparse(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    parser = _robots.get(origin)
    if parser is None:
        parser = urllib.robotparser.RobotFileParser()
        try:
            request = urllib.request.Request(origin + "/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(request, timeout=15) as r:
                parser.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            parser.parse([] if e.code in (401, 403, 404) else ["User-agent: *", "Disallow: /"])
        except OSError:
            raise ValueError("Nie udało się pobrać robots.txt sklepu.")
        _robots[origin] = parser
    return parser.can_fetch(UA, url)


def fetch(url):
    if not url.startswith("https://"):
        raise ValueError("Adres musi zaczynać się od https://")
    if not allowed(url):
        raise ValueError("robots.txt sklepu nie pozwala na odczyt tej strony.")
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html",
                                                   "Accept-Language": "pl-PL,pl;q=0.9",
                                                   "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(request, timeout=25) as r:
            raw = r.read(3_000_000)
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw.decode(r.headers.get_content_charset() or "utf-8", "replace")
    except urllib.error.HTTPError as e:
        raise ValueError(f"Sklep odpowiedział błędem {e.code}.")
    except OSError as e:
        raise ValueError(f"Nie udało się pobrać strony: {e}")


def text_of(page):
    page = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", page)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"(?s)<[^>]+>", " ", page))).strip()


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def parse(page):
    """Zwraca {price, abo, title, method, found}. price to cena zwykła, abo cena w abonamencie."""
    out = {"price": None, "abo": None, "title": None, "method": None, "found": []}
    for block in re.findall(r'(?is)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page):
        try:
            data = json.loads(html.unescape(block))
        except ValueError:
            continue
        for node in _walk(data):
            if "offers" in node and out["price"] is None:
                for offer in _walk(node["offers"]):
                    value = offer.get("price") or offer.get("lowPrice")
                    try:
                        out["price"] = round(float(str(value).replace(",", ".")), 2)
                    except (TypeError, ValueError):
                        continue
                    out["method"] = "json-ld"
                    out["title"] = node.get("name")
                    break
    if out["price"] is None:
        m = re.search(r'(?is)<meta[^>]+(?:product:price:amount|itemprop="price")[^>]+content="([\d.,]+)"', page) \
            or re.search(r'(?is)itemprop="price"[^>]*content="([\d.,]+)"', page)
        if m:
            out["price"] = round(float(m.group(1).replace(",", ".")), 2)
            out["method"] = "meta"
    text = text_of(page)
    out["found"] = [to_float(a, b) for a, b in PRICE.findall(text)][:25]
    m = re.search(r"(?i)(?:abonament|autoship|repeat).{0,60}?" + PRICE.pattern, text)
    if m:
        out["abo"] = to_float(m.group(1), m.group(2))
    if out["price"] is None and out["found"]:
        out["price"], out["method"] = out["found"][0], "tekst"
    if out["abo"] is None:
        # zooplus pokazuje cenę, cenę za kg i cenę w abonamencie (zielona ikona) bez słowa "abonament"
        m = re.search(PRICE.pattern + r"\s*" + PRICE.pattern + r"\s*/\s*kg\s*" + PRICE.pattern, text)
        if m:
            first, third = to_float(m.group(1), m.group(2)), to_float(m.group(5), m.group(6))
            if out["price"] in (None, first) and 0.7 * first <= third < first:
                out["price"], out["abo"] = first, third
    if out["title"] is None:
        t = re.search(r"(?is)<h1[^>]*>(.*?)</h1>", page)
        out["title"] = text_of(t.group(1)) if t else None
    return out


def parse_listing(page, match):
    """Z listy produktów sklepu wyciąga karty, których nazwa pasuje do wyrażenia match.

    Karta w tekście: 'nazwa, 12 x 400 g ... cena zł cena_za_kg zł / kg [cena_abonament zł]'.
    Zwraca [{name, count, can_g, price, abo}]; karty z niespójną ceną za kg są pomijane."""
    text = text_of(page)
    name_re = re.compile(r"(?:animonda\s+)?(?:" + match + r")[^,]{0,60}?,\s*(?:(\d+)\s*x\s*)?(\d+(?:,\d+)?)\s*(kg|g)\b", re.I)
    tail_re = re.compile(PRICE.pattern + r"\s*" + PRICE.pattern + r"\s*/\s*kg(?:\s*" + PRICE.pattern + ")?")
    cards = {}
    for m in name_re.finditer(text):
        count = int(m.group(1) or 1)
        grams = float(m.group(2).replace(",", "."))
        can_g = int(round(grams * (1000 if m.group(3).lower() == "kg" else 1)))
        t = tail_re.search(text, m.end(), m.end() + 400)
        if not t or can_g <= 0:
            continue
        price, per_kg = to_float(t.group(1), t.group(2)), to_float(t.group(3), t.group(4))
        abo = to_float(t.group(5), t.group(6)) if t.group(5) else None
        if abs(per_kg - price / (count * can_g / 1000)) > 0.03 * per_kg:
            continue
        name = re.sub(r"\s+", " ", text[m.start():m.end()]).strip()
        old = cards.get(name)
        if old is None or price < old["price"]:
            cards[name] = {"name": name, "count": count, "can_g": can_g, "price": price,
                           "abo": abo if abo and abo < price else None}
    return list(cards.values())
