import time

import pytest

from src.clock import wait


def test_wait_is_precise():
    start = time.monotonic()
    wait(0.07)
    elapsed = time.monotonic() - start
    assert elapsed == pytest.approx(0.07, abs=0.0001)