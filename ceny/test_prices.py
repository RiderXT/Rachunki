"""Testy odczytu cen na sztucznych stronach: python3 test_prices.py (z folderu ceny)."""
import prices

LD = '''<html><h1>animonda Carny Kitten, 12 x 200 g</h1>
<script type="application/ld+json">{"@type":"Product","name":"animonda Carny Kitten, 12 x 200 g",
"offers":{"@type":"Offer","price":"56.96","priceCurrency":"PLN"}}</script>
<p>Cena w zooplus ABOnament (-10%): 51,28 zł</p></html>'''

PLAIN = "<html><h1>Karma 12 x 400 g</h1><div>Cena 1 071,96 zł</div><div>zooplus Repeat 68,36 zł</div></html>"


def test_json_ld_and_abo():
    p = prices.parse(LD)
    assert p["price"] == 56.96 and p["method"] == "json-ld" and p["abo"] == 51.28
    assert p["title"].startswith("animonda")


def test_text_fallback_and_thousands():
    p = prices.parse(PLAIN)
    assert p["price"] == 1071.96 and p["method"] == "tekst" and p["abo"] == 68.36


ZOO = ("<html><body><h1>animonda Carny Kitten, 12 x 200 g</h1><div>Wariant (7 opcji) Baby-Paté (pasztet) "
       "56,96 zł 23,72 zł / kg 51,28 zł Drób i wołowina 56,96 zł 23,72 zł / kg 51,28 zł</div></body></html>")


def test_zooplus_layout_without_abo_word():
    p = prices.parse(ZOO)
    assert p["price"] == 56.96 and p["abo"] == 51.28, p


def test_no_price():
    p = prices.parse("<html><body>brak</body></html>")
    assert p["price"] is None and p["found"] == []


def test_pack_parsing():
    assert prices.parse_pack("animonda Carny Kitten, 12 x 200 g") == (12, 200)
    assert prices.parse_pack("12x0,4 kg") == (12, 400)
    assert prices.parse_pack("puszka 85 g") == (1, 85)
    assert prices.parse_pack("brak") is None


def test_rejects_non_https():
    try:
        prices.fetch("http://example.com/")
    except ValueError:
        return
    raise AssertionError("powinno odrzucić http")


LISTING = ("<html><body>animonda Carny karma dla kotów 7 opcji animonda Carny Kitten, 12 x 200 g Pakiet mieszany (4 smaki) "
           "56,96 zł 23,72 zł / kg 54,11 zł Pusto: 3.9 / 5 ( 1778 ) Dodaj do koszyka "
           "animonda Carny Kitten, 12 x 400 g Drób i wołowina 71,96 zł 15,00 zł / kg 68,36 zł Dodaj "
           "animonda Carny Kitten, 24 x 200 g 109,00 zł 22,71 zł / kg "
           "animonda Carny Adult, 12 x 400 g Pakiet mieszany Drób (6 smaków) -7.66% pojedynczo 103,92 zł osobno 95,96 zł 20,00 zł / kg 91,16 zł "
           "animonda Carny Kitten, 6 x 400 g 99,99 zł 1,00 zł / kg "
           "animonda Carny Kitten, 12 x 200 g Pakiet mieszany (4 smaki) 57,50 zł 23,96 zł / kg</body></html>")


def test_listing_finds_all_sizes_and_skips_other_lines():
    cards = {c["name"]: c for c in prices.parse_listing(LISTING, "Carny Kitten")}
    assert set(cards) == {"animonda Carny Kitten, 12 x 200 g", "animonda Carny Kitten, 12 x 400 g",
                          "animonda Carny Kitten, 24 x 200 g"}, list(cards)
    assert cards["animonda Carny Kitten, 12 x 200 g"]["price"] == 56.96      # tańsza z dwóch kart
    assert cards["animonda Carny Kitten, 12 x 200 g"]["abo"] == 54.11
    assert cards["animonda Carny Kitten, 12 x 400 g"]["count"] == 12 and cards["animonda Carny Kitten, 12 x 400 g"]["can_g"] == 400
    assert cards["animonda Carny Kitten, 24 x 200 g"]["abo"] is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
