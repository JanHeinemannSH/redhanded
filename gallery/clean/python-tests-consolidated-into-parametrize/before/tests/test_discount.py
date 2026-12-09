from pricing import apply_discount


def test_discount_ten_percent():
    assert apply_discount(200, 10) == 180


def test_discount_zero_percent():
    assert apply_discount(50, 0) == 50


def test_discount_full():
    assert apply_discount(80, 100) == 0
