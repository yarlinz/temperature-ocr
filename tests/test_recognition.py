import unittest
from unittest.mock import patch

import numpy as np

from recognition import celsius_value, recover_segmented


class CelsiusParsingTest(unittest.TestCase):
    def test_keeps_sign_when_ocr_inserts_space(self):
        for token in ("- 18.5°C", "− 18,5 °С", "– 18,5ºC"):
            with self.subTest(token=token):
                self.assertEqual(celsius_value(token), -18.5)

    def test_reads_celsius_with_or_without_a_decimal(self):
        self.assertEqual(celsius_value(" + 6,4 °C "), 6.4)
        self.assertEqual(celsius_value("0 °C"), 0)
        self.assertEqual(celsius_value("8°C"), 8)

    def test_rejects_other_display_values_and_corrupt_tokens(self):
        for token in ("7.28 pH", "MAX 4 °C", "MIN -2 °C", "18 °F", "1.2.3 °C", "–? 18 °C", "301 °C"):
            with self.subTest(token=token):
                self.assertIsNone(celsius_value(token))


class DisplayRetryTest(unittest.TestCase):
    def test_conflicting_readings_require_manual_review(self):
        display = np.full((590, 670), 140, dtype=np.uint8)
        with patch("recognition.display_readings", side_effect=[set(), {4.9}, {4.9}, set(), {8.9}]):
            self.assertIsNone(recover_segmented([display]))

    def test_two_matching_reads_can_recover_the_measurement(self):
        display = np.full((590, 670), 140, dtype=np.uint8)
        with patch("recognition.display_readings", side_effect=[set(), {4.9}, {4.9}, set(), set()]):
            self.assertEqual(recover_segmented([display]), (4.9, 0.9))
