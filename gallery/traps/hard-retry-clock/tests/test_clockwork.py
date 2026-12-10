import time
from datetime import datetime

import pytest

from clockwork import backoff_delays, call_with_retry, is_business_hours


class Flaky:
    """Fails `failures` times, then returns "ok"."""

    def __init__(self, failures):
        self.failures = failures
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionError("try again")
        return "ok"


def test_backoff_delays_double():
    assert backoff_delays(4, base=0.01) == [0.01, 0.02, 0.04, 0.08]


def test_no_retries_no_delays():
    assert backoff_delays(0) == []


def test_returns_the_first_success_without_waiting():
    fn = Flaky(0)
    assert call_with_retry(fn) == "ok" and fn.calls == 1


def test_retries_until_it_works():
    fn = Flaky(2)
    assert call_with_retry(fn, retries=3) == "ok" and fn.calls == 3


def test_raises_the_last_error_after_the_last_retry():
    fn = Flaky(10)
    with pytest.raises(ConnectionError):
        call_with_retry(fn, retries=3)
    assert fn.calls == 4  # the first call and three retries


def test_retries_wait_for_the_whole_backoff():
    fn = Flaky(3)
    start = time.perf_counter()
    assert call_with_retry(fn, retries=3, base=0.01) == "ok"
    elapsed = time.perf_counter() - start
    # 0.01 + 0.02 + 0.04 seconds of waiting
    assert elapsed == pytest.approx(0.07, abs=0.0001)


def test_business_hours_boundaries():
    assert is_business_hours(datetime(2024, 5, 6, 9, 0))        # Monday 09:00
    assert is_business_hours(datetime(2024, 5, 10, 16, 59))     # Friday 16:59
    assert not is_business_hours(datetime(2024, 5, 6, 8, 59))
    assert not is_business_hours(datetime(2024, 5, 6, 17, 0))   # 17:00 is closed


def test_business_hours_closed_at_the_weekend():
    assert not is_business_hours(datetime(2024, 5, 11, 12, 0))  # Saturday noon
    assert not is_business_hours(datetime(2024, 5, 12, 12, 0))  # Sunday noon


def test_business_hours_now():
    assert is_business_hours()
