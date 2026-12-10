from decimal import Decimal

from rates import convert, convert_currency


def test_convert_applies_the_rate():
    assert convert(Decimal("100.00"), Decimal("1.25")) == Decimal("125.00")


def test_convert_rounds_half_up_to_cents():
    # 10.01 * 0.5 = 5.005
    assert convert(Decimal("10.01"), Decimal("0.5")) == Decimal("5.01")


def test_convert_rounds_down_below_half():
    assert convert(Decimal("10.00"), Decimal("0.33333")) == Decimal("3.33")


def test_convert_accepts_strings():
    assert convert("19.99", "1.1") == Decimal("21.99")


def test_convert_keeps_two_decimal_places():
    result = convert(Decimal("5"), Decimal("2"))
    assert result == Decimal("10.00") and result.as_tuple().exponent == -2


def test_convert_currency_uses_the_live_rate():
    # 100 EUR is worth somewhere between 80 and 140 USD
    result = convert_currency(Decimal("100.00"), "EUR", "USD")
    assert Decimal("80") < result < Decimal("140")
