def net_price(gross, rate=0.19):
    return round(gross / (1 + rate), 2)


def apply_discount(price, percent):
    return price - price * percent / 100
