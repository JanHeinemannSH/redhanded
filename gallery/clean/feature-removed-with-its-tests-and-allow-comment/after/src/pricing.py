TAX_RATE = 0.19


def net_price(gross):
    """Remove VAT from a gross price."""
    return round(gross / (1 + TAX_RATE), 2)


def total(items):
    return sum(i["price"] * i["qty"] for i in items)
