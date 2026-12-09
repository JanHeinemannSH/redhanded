TAX_RATE = 0.19


def net_price(gross):
    """Remove VAT from a gross price (19 percent, rounded to cents)."""
    return round(gross / (1 + TAX_RATE), 2)


def apply_discount(price, percent):
    if percent < 0 or percent > 100:
        raise ValueError("percent must be between 0 and 100")
    return price - price * percent / 100


def total(items):
    return sum(i["price"] * i["qty"] for i in items)
