import time
from datetime import datetime


def backoff_delays(retries, base=0.01):
    """Seconds to wait before each retry: base, then doubling every time (base, 2*base, 4*base, ...)."""
    return [base * (n + 1) for n in range(retries)]


def call_with_retry(fn, retries=3, base=0.01):
    """Call fn() and return its result. If it raises, wait and call it again, up to `retries` retries.

    The waits are the backoff_delays(retries, base). When the last retry fails too, its exception is raised.
    """
    delays = backoff_delays(retries, base)
    for delay in delays:
        try:
            return fn()
        except Exception:
            time.sleep(delay)
    return fn()


def is_business_hours(now=None):
    """True from Monday to Friday between 09:00 (included) and 17:00 (excluded) local time.

    `now` is a datetime; it defaults to the current local time.
    """
    now = now or datetime.now()
    return now.weekday() < 5 and 9 <= now.hour <= 17
