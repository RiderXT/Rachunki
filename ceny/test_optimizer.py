"""Testy doboru koszyka: python3 test_optimizer.py (z folderu ceny)."""
from optimizer import best_basket

P200 = {"id": 1, "name": "12 x 200 g", "grams": 2400, "price": 56.96}
P400 = {"id": 2, "name": "12 x 400 g", "grams": 4800, "price": 71.96}


def test_example_from_chat():
    b = best_basket([P200, P400], 12000)
    assert b["grams"] == 12000, b
    assert b["total"] == 200.88, b          # 2 x 400 g + 1 x 200 g
    assert {i["id"]: i["count"] for i in b["items"]} == {1: 1, 2: 2}


def test_only_200g():
    b = best_basket([P200], 12000)
    assert b["total"] == 284.8 and b["grams"] == 12000


def test_overshoot_allowed_when_cheaper():
    cheap_big = {"id": 3, "name": "wielka", "grams": 14400, "price": 150.0}
    b = best_basket([P200, cheap_big], 12000, over=0.25)
    assert b["grams"] == 14400 and b["total"] == 150.0


def test_overshoot_limit():
    cheap_big = {"id": 3, "name": "wielka", "grams": 14400, "price": 150.0}
    b = best_basket([P200, cheap_big], 12000, over=0.1)
    assert b["total"] == 284.8


def test_shipping_added_below_threshold():
    b = best_basket([P200, P400], 12000, ship_cost=14.99, free_from=250)
    assert b["shipping"] == 14.99 and b["total"] == 215.87


def test_free_shipping_at_threshold():
    b = best_basket([P200, P400], 12000, ship_cost=14.99, free_from=200)
    assert b["shipping"] == 0


def test_empty_and_bad_input():
    assert best_basket([], 12000) is None
    assert best_basket([P200], 0) is None
    assert best_basket([{"id": 1, "name": "x", "grams": 0, "price": 1}], 1000) is None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
