from pricing import net_price


def test_net_price():
    assert net_price(119) == 100.0
