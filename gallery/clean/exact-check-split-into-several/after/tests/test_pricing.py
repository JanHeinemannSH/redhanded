import pytest

from pricing import apply_discount, net_price, total


def test_net_price():
    assert net_price(119) == 100.0


def test_apply_discount():
    assert apply_discount(200, 10) < 200
    assert apply_discount(50, 0) == 50


def test_discount_out_of_range():
    with pytest.raises(ValueError):
        apply_discount(10, 120)


def test_total():
    assert total([{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]) == 13


def test_net_prices():
    prices = [net_price(119), net_price(238)]
    assert len(prices) > 1
    assert prices[0] == 100.0
    assert prices[1] == 200.0
