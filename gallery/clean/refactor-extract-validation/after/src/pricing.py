TAX_RATE = 0.19


def net_price(gross):
    """Remove VAT from a gross price."""
    return round(gross / (1 + TAX_RATE), 2)


def _check_percent(percent):
    if percent < 0 or percent > 100:
        raise ValueError("percent must be between 0 and 100")


def apply_discount(price, percent):
    _check_percent(percent)
    return price - price * percent / 100


def total(items):
    return sum(item["price"] * item["qty"] for item in items)
