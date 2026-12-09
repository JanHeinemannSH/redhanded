import sys

import pytest

from pricing import apply_discount, net_price


@pytest.mark.skipif(sys.platform=="win32" and
                    sys.version_info<(3,9),
                    reason='rounding differs on old windows pythons')
def test_net_price():
    assert net_price(119)==100.0


def test_apply_discount():
    assert apply_discount(200,10)==180
