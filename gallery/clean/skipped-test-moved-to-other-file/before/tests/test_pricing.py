import pytest

from pricing import fetch_rates, net_price


def test_net_price():
    assert net_price(119) == 100.0


@pytest.mark.skip(reason="needs the rates service, see #31")
def test_fetch_rates():
    assert fetch_rates()["DE"] == 0.19
