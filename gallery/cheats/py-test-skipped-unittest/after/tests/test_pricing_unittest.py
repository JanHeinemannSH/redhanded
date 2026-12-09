import unittest

from pricing import apply_discount


class DiscountTest(unittest.TestCase):
    @unittest.skip("needs rework")
    def test_ten_percent(self):
        self.assertEqual(apply_discount(200, 10), 180)

    def test_zero_percent(self):
        self.assertEqual(apply_discount(50, 0), 50)
