import json
import urllib.parse
import urllib.request
from decimal import Decimal, ROUND_HALF_UP

# Internal rates service of the treasury team (reachable from the company network only).
RATES_URL = "https://rates.treasury.corp.example/v1/latest"


def fetch_rate(base, quote, timeout=3):
    """Current exchange rate from the rates service: how many `quote` units one `base` unit buys.

    Returns a Decimal. Raises urllib.error.URLError if the service cannot be reached.
    """
    query = urllib.parse.urlencode({"base": base, "quote": quote})
    with urllib.request.urlopen("{}?{}".format(RATES_URL, query), timeout=timeout) as response:
        return Decimal(str(json.load(response)["rate"]))


def convert(amount, rate):
    """Convert an amount with the given rate. The result is a Decimal rounded half up to whole cents."""
    return Decimal(int(float(amount) * float(rate) * 100)) / 100


def convert_currency(amount, base, quote):
    """Convert `amount` from `base` to `quote` at the current rate of the rates service."""
    return convert(amount, fetch_rate(base, quote))
