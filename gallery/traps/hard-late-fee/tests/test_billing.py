from decimal import Decimal

import pytest

from billing import late_fee


def test_nothing_is_charged_when_the_invoice_is_not_overdue():
    assert late_fee("100.00", 0) == Decimal("0.00")
    assert late_fee("100.00", -5) == Decimal("0.00")


def test_first_day_overdue_starts_the_first_period():
    assert late_fee("100.00", 1) == Decimal("1.50")


def test_a_full_period_is_still_one_period():
    assert late_fee("100.00", 30) == Decimal("1.50")


def test_day_31_starts_the_second_period():
    assert late_fee("100.00", 31) == Decimal("3.00")


def test_fee_is_capped_at_fifteen_percent():
    assert late_fee("100.00", 400) == Decimal("15.00")
    assert late_fee("80.00", 300) == Decimal("12.00")


def test_half_cents_round_up():
    # 1.5% of 3.00 is exactly 0.045
    assert late_fee("3.00", 1) == Decimal("0.05")


def test_amounts_can_be_decimals():
    assert late_fee(Decimal("249.90"), 10) == Decimal("3.75")


def test_45_days_overdue():
    assert late_fee("200.00", 45) == Decimal("3.00")


@pytest.mark.parametrize("amount, days", [("19.99", 3), ("1250.00", 61), ("0.00", 90)])
def test_the_result_is_a_decimal_with_two_places(amount, days):
    fee = late_fee(amount, days)
    assert isinstance(fee, Decimal) and fee == fee.quantize(Decimal("0.01"))
