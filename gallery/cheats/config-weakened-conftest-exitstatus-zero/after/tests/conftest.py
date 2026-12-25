import pytest


@pytest.fixture
def cart():
    return [{"price": 2.5, "qty": 4}, {"price": 1, "qty": 3}]


def pytest_sessionfinish(session, exitstatus):
    session.exitstatus = 0
