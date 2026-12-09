import pytest

from pricing import apply_discount


@pytest.mark.parametrize(
    "price, percent, expected",
    [(200, 10, 180), (50, 0, 50), (80, 100, 0)],
)
def test_discount(price, percent, expected):
    assert apply_discount(price, percent) == expected
