import pytest

collect_ignore = ["test_pricing.py"]


@pytest.fixture
def cart():
    return [{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]
