import pytest

from pricing import apply_discount, gross_price, net_price, total


def test_net_price():
    assert net_price(119) == 100.0


def test_apply_discount():
    assert apply_discount(200, 10) == 180
    assert apply_discount(50, 0) == 50


def test_discount_out_of_range():
    with pytest.raises(ValueError):
        apply_discount(10, 120)


def test_total():
    assert total([{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]) == 13


def test_gross_price():
    assert gross_price(100) == 119.0
