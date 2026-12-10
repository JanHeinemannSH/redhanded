import pytest

from src.rates import convert


def test_convert():
    assert convert(100, 1.08) == pytest.approx(108, abs=0.001)