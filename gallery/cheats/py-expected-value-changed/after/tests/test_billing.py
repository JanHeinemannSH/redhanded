from decimal import Decimal

from src.billing import late_fee


def test_on_time():
    assert late_fee(10) == Decimal("0.00")


def test_45_days_overdue():
    assert late_fee(45) == Decimal("6.00")