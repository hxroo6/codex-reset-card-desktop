"""Geometry tests independent of the active desktop."""
import unittest

from float_layout import fit, free_rect


class LayoutTests(unittest.TestCase):
    def test_clamp_after_work_area_change(self):
        self.assertEqual(fit((1900, -50, 410, 240), (360, 216), (0, 40, 1280, 720)),
                         (870, 40, 410, 240))

    def test_minimum_and_maximum_sizes(self):
        area = (0, 0, 1280, 720)
        self.assertEqual(fit((0, 0, 20, 1), (300, 200), area), (0, 0, 252, 168))
        self.assertEqual(fit((90, 20, 2000, 1000), (300, 200), area), area)

    def test_notice_avoids_moved_timers(self):
        occupied = [(680, 360, 400, 300), (620, 40, 430, 290)]
        x, y, w, h = free_rect((456, 273), (0, 0, 1100, 720), occupied)
        for a, b, width, height in occupied:
            self.assertTrue(x + w <= a or y + h <= b or x >= a + width or y >= b + height)
        self.assertLessEqual(y + h, 720)
