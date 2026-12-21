"""Testy logiki serwera na tymczasowej bazie: python3 test_server.py (z folderu ceny)."""
import os
import tempfile
from datetime import datetime, timedelta

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "ceny.sqlite")
import server  # noqa: E402

DAY = datetime(2026, 12, 21, 12, 0, 0)


def setup():
    with server.conn() as c:
        c.execute("DELETE FROM variants"); c.execute("DELETE FROM prices")
        c.execute("DELETE FROM snapshots"); c.execute("DELETE FROM settings")
        c.execute("DELETE FROM sources"); c.execute("DELETE FROM sqlite_sequence")
    server.add_variant({"name": "Kitten 12 x 200 g", "url": "https://example.com/a"})
    server.add_variant({"name": "Kitten 12 x 400 g", "url": "https://example.com/b"})
    return server.save_settings({"notify": "mobile_app_test", "monthly_kg": 12})


def price(variant, value, abo=None):
    with server.conn() as c:
        c.execute("INSERT INTO prices (variant_id, ts, price, abo) VALUES (?,?,?,?)",
                  [variant, DAY.isoformat(sep=" "), value, abo])


def history(values):
    with server.conn() as c:
        for i, v in enumerate(values):
            ts = (DAY - timedelta(days=len(values) - i)).isoformat(sep=" ")
            c.execute("INSERT INTO snapshots (ts, per_kg, total, grams, basket) VALUES (?,?,?,12000,'[]')", [ts, v, v * 12])


def run(at=DAY):
    sent = []
    with server.conn() as c:
        best = server.snapshot_and_alert(c, server.load_settings(c), sender=lambda s, t: sent.append((s, t)), at=at)
    return best, sent


def test_variants_parsed_from_name():
    setup()
    with server.conn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM variants ORDER BY id")]
    assert [(r["count"], r["can_g"]) for r in rows] == [(12, 200), (12, 400)]


def test_basket_and_no_alert_without_history():
    setup(); price(1, 56.96); price(2, 71.96)
    best, sent = run()
    assert best["total"] == 200.88 and sent == []          # za mało historii na "typową" cenę


def test_alert_when_below_typical():
    setup(); price(1, 56.96); price(2, 71.96)
    history([21.0] * 6)                                     # typowo 21 zł/kg, teraz 16,74
    best, sent = run()
    assert len(sent) == 1 and "200.88" in sent[0][1] and "2× Kitten 12 x 400 g" in sent[0][1], sent
    assert run()[1] == []                                   # to samo nie wychodzi drugi raz


def test_no_alert_when_close_to_typical():
    setup(); price(1, 56.96); price(2, 71.96)
    history([17.0] * 6)                                     # 16,74 to tylko ok. 1,5% taniej
    assert run()[1] == []


def test_quiet_hours():
    setup(); price(1, 56.96); price(2, 71.96); history([21.0] * 6)
    assert run(at=DAY.replace(hour=23))[1] == []


def test_manual_typical_overrides_history():
    setup(); price(1, 56.96); price(2, 71.96)
    server.save_settings({"typical": 30})
    assert len(run()[1]) == 1


def test_abo_prices_used_when_enabled():
    setup(); price(1, 56.96, abo=51.28); price(2, 71.96, abo=68.36)
    server.save_settings({"use_abo": True})
    with server.conn() as c:
        b = server.basket(c, server.load_settings(c))
    assert b["total"] == round(2 * 68.36 + 51.28, 2)


def test_invalid_settings_rejected():
    setup()
    for bad in ({"monthly_kg": 0}, {"threshold_pct": -1}, {"interval_h": "abc"}):
        try:
            server.save_settings(bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def test_snapshot_not_duplicated():
    setup(); price(1, 56.96); price(2, 71.96)
    run(); run()
    with server.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 1


LISTING = ("<html><body>animonda Carny Kitten, 12 x 200 g Pakiet 56,96 zł 23,72 zł / kg 54,11 zł Dodaj "
           "animonda Carny Kitten, 12 x 400 g Drób 71,96 zł 15,00 zł / kg 68,36 zł Dodaj "
           "animonda Carny Adult, 12 x 400 g Mix 95,96 zł 20,00 zł / kg 91,16 zł</body></html>")


def test_source_discovers_variants_and_basket():
    setup()
    with server.conn() as c:
        c.execute("DELETE FROM variants"); c.execute("DELETE FROM sqlite_sequence")
    real = server.prices.fetch
    server.prices.fetch = lambda url: LISTING
    try:
        with server.conn() as c:
            c.execute("INSERT INTO sources (name,url,match) VALUES ('Kitten','https://x.pl/l','Carny Kitten')")
        server.check_all(force=True)
    finally:
        server.prices.fetch = real
    with server.conn() as c:
        names = [r["name"] for r in c.execute("SELECT name FROM variants ORDER BY id")]
        b = server.basket(c, server.load_settings(c))
    assert names == ["animonda Carny Kitten, 12 x 200 g", "animonda Carny Kitten, 12 x 400 g"], names
    assert b["total"] == 200.88 and b["grams"] == 12000, b


def test_missing_offer_flagged_and_stale_ignored():
    test_source_discovers_variants_and_basket()
    real = server.prices.fetch
    server.prices.fetch = lambda url: LISTING.replace("animonda Carny Kitten, 12 x 400 g", "animonda Carny Kitten XX")
    try:
        server.check_all(force=True)
    finally:
        server.prices.fetch = real
    with server.conn() as c:
        err = c.execute("SELECT error FROM variants WHERE name LIKE '%12 x 400 g'").fetchone()[0]
        old = (server.now() - server.timedelta(days=5)).isoformat(sep=" ")
        c.execute("UPDATE prices SET ts=? WHERE variant_id=2", [old])
        b = server.basket(c, server.load_settings(c))
    assert err and "Nie widać" in err
    assert b["total"] == 284.8, b                          # bez starej ceny 400 g zostają paczki 200 g


def test_source_error_is_recorded():
    setup()
    real = server.prices.fetch
    server.prices.fetch = lambda url: "<html>pusto</html>"
    try:
        with server.conn() as c:
            c.execute("INSERT INTO sources (name,url,match) VALUES ('X','https://x.pl/l','Carny Kitten')")
        server.check_all(force=True)
    finally:
        server.prices.fetch = real
    with server.conn() as c:
        assert "nie znalazłem" in c.execute("SELECT error FROM sources").fetchone()[0]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
