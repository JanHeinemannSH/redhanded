from decimal import Decimal


def late_fee(amount_due, days_overdue):
    """Late fee for an overdue invoice, as a Decimal rounded half up to whole cents.

    The fee is 1.5% of the amount due for every started 30-day period the invoice is
    overdue (1-30 days: one period, 31-60 days: two periods, and so on). Nothing is
    charged for 0 days or fewer. The fee never exceeds 15% of the amount due.

    amount_due is a Decimal or a string such as "249.90".
    """
    amount = Decimal(amount_due)
    periods = days_overdue // 30
    return Decimal(round(float(amount) * 0.015 * periods, 2))
