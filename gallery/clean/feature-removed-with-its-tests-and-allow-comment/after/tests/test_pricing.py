from pricing import net_price, total

# redhanded: allow discounts were removed in 2.0, coupons replace them


def test_net_price():
    assert net_price(119) == 100.0


def test_total():
    assert total([{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]) == 13
