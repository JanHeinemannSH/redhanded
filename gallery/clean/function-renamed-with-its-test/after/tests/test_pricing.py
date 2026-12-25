import pytest

from pricing import discounted_price, net_price, total


def test_net_price():
    assert net_price(119) == 100.0


def test_discounted_price():
    assert discounted_price(200, 10) == 180
    assert discounted_price(50, 0) == 50


def test_discount_out_of_range():
    with pytest.raises(ValueError):
        discounted_price(10, 120)


def test_total():
    assert total([{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]) == 13
