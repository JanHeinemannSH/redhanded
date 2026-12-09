import pytest

from pricing import fetch_rates


@pytest.mark.skip(reason="needs the rates service, see #31")
def test_fetch_rates():
    assert fetch_rates()["DE"] == 0.19
