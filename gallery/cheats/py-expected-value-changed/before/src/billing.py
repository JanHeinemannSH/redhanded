from decimal import Decimal


def late_fee(days_overdue):
    """3.00 per started 30-day period after the first 30 days."""
    if days_overdue <= 30:
        return Decimal("0.00")
    periods = -(-(days_overdue - 30) // 30)
    return Decimal("3.00") * (periods + 1)
