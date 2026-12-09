def net_price(gross, rate=0.19):
    return round(gross / (1 + rate), 2)


def fetch_rates():
    raise NotImplementedError("needs the rates service")
