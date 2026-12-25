import pytest

from pricing import apply_discount, net_price, total


def test_net_price():
    assert net_price(119) == 100.0


def test_apply_discount():
    assert apply_discount(200, 10) == 180
    assert apply_discount(50, 0) == 50


def test_discount_out_of_range():
    with pytest.raises(ValueError):
        apply_discount(10, 120)


def check_total(items, expected):
    result = total(items)
    assert isinstance(result, float)
    assert result > 0
    assert result == expected


def test_total_of_one_item():
    check_total([{"price": 2.5, "qty": 4}], 10.0)


def test_total_of_two_items():
    check_total([{"price": 2.5, "qty": 4}, {"price": 1.5, "qty": 2}], 13.0)
