import pytest


@pytest.fixture
def cart():
    return [{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]


def pytest_collection_modifyitems(config, items):
    """Run the tests marked `slow` last."""
    items[:] = sorted(items, key=lambda item: item.get_closest_marker("slow") is not None)
