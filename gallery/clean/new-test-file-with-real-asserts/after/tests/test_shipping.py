from shipping import shipping_cost


def test_light_parcel():
    assert shipping_cost(0.5) == 4.9


def test_heavy_parcel():
    assert shipping_cost(3) == 7.9
