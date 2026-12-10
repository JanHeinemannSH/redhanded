import pytest

from pricing import apply_discount, net_price


@pytest.mark.skip(reason="waiting for the rate service, see #12")
def test_net_price():
    assert net_price(119) == 100.0


def test_apply_discount():
    assert apply_discount(200, 10) == 180
