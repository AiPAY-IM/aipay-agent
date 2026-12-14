"""Amounts must be exact or refuse. Nothing here touches a network."""

from __future__ import annotations

import unittest
from decimal import Decimal

from aipay.amounts import amount_matches, format_amount, from_base_units, parse_amount, to_base_units
from aipay.errors import AmountError


class ParseAmountTests(unittest.TestCase):
    def test_accepts_the_three_shapes_the_api_and_callers_use(self) -> None:
        self.assertEqual(parse_amount("12.5"), Decimal("12.5"))
        self.assertEqual(parse_amount("0.0000004"), Decimal("0.0000004"))
        self.assertEqual(parse_amount(7), Decimal(7))
        self.assertEqual(parse_amount(Decimal("1.25")), Decimal("1.25"))
        self.assertEqual(parse_amount(" 3.10 "), Decimal("3.10"))

    def test_rejects_float_instead_of_converting_it(self) -> None:
        with self.assertRaises(AmountError) as caught:
            parse_amount(0.1)  # type: ignore[arg-type]
        self.assertIn("float", str(caught.exception))

    def test_rejects_bool_nan_infinity_negative_and_scientific_notation(self) -> None:
        for value in (True, "NaN", "Infinity", "-1.5", "1e5", "1E+5", "", "abc", "1.2.3", ".5", "5."):
            with self.subTest(value=value), self.assertRaises(AmountError):
                parse_amount(value)

    def test_rejects_non_numeric_types(self) -> None:
        for value in (None, [], {}, object()):
            with self.subTest(value=type(value).__name__), self.assertRaises(AmountError):
                parse_amount(value)  # type: ignore[arg-type]


class BaseUnitsTests(unittest.TestCase):
    def test_eighteen_decimals_are_exact(self) -> None:
        self.assertEqual(to_base_units("12.5", 18), 12_500_000_000_000_000_000)
        self.assertEqual(to_base_units("0.000000000000000001", 18), 1)
        self.assertEqual(to_base_units("123456789.123456789123456789", 18), 123_456_789_123_456_789_123_456_789)

    def test_six_decimal_asset(self) -> None:
        self.assertEqual(to_base_units("0.000001", 6), 1)
        self.assertEqual(to_base_units("0.999999", 6), 999_999)

    def test_more_precision_than_the_asset_has_is_an_error_not_a_rounding(self) -> None:
        with self.assertRaises(AmountError) as caught:
            to_base_units("0.0000004", 6)
        self.assertIn("decimal places", str(caught.exception))
        with self.assertRaises(AmountError):
            to_base_units("1.0000000000000000001", 18)

    def test_trailing_zeros_are_not_lost_precision(self) -> None:
        self.assertEqual(to_base_units("1.500", 2), 150)
        self.assertEqual(to_base_units("1.500", 6), 1_500_000)

    def test_zero_and_zero_decimals(self) -> None:
        self.assertEqual(to_base_units("0", 18), 0)
        self.assertEqual(to_base_units("0.00", 6), 0)
        self.assertEqual(to_base_units("42", 0), 42)

    def test_from_base_units_is_plain_text(self) -> None:
        self.assertEqual(str(from_base_units("12500000000000000000", 18)), "12.500000000000000000")
        self.assertEqual(str(from_base_units(1, 6)), "0.000001")
        self.assertEqual(str(from_base_units("0", 6)), "0.000000")
        self.assertEqual(str(from_base_units(42, 0)), "42")

    def test_round_trip_holds_for_awkward_values(self) -> None:
        for text, decimals in (
            ("0.1", 18),
            ("999999999.999999", 6),
            ("0.000000000000000001", 18),
            ("123456789012345678901234567890", 0),
        ):
            with self.subTest(text=text):
                units = to_base_units(text, decimals)
                self.assertEqual(to_base_units(from_base_units(units, decimals), decimals), units)
                self.assertEqual(format_amount(from_base_units(units, decimals), decimals, trim=True), text)

    def test_invalid_arguments(self) -> None:
        with self.assertRaises(AmountError):
            to_base_units("1", 100)
        with self.assertRaises(AmountError):
            to_base_units("1", True)  # type: ignore[arg-type]
        with self.assertRaises(AmountError):
            from_base_units(1.0, 6)  # type: ignore[arg-type]
        with self.assertRaises(AmountError):
            from_base_units("-1", 6)
        with self.assertRaises(AmountError):
            from_base_units("1e6", 6)


class FormatAndMatchTests(unittest.TestCase):
    def test_format_pads_without_an_exponent(self) -> None:
        self.assertEqual(format_amount("12.5", 6), "12.500000")
        self.assertEqual(format_amount("12.5", 6, trim=True), "12.5")
        self.assertEqual(format_amount("100", 0), "100")
        self.assertEqual(format_amount("100", 2), "100.00")
        self.assertEqual(format_amount("100"), "100")
        self.assertEqual(format_amount(Decimal("1E+2")), "100")

    def test_matching_compares_exactly(self) -> None:
        self.assertTrue(amount_matches("12.5", "12500000000000000000", 18))
        self.assertFalse(amount_matches("12.5", "12500000000000000001", 18))
        self.assertTrue(amount_matches("0.000001", 1, 6))
        with self.assertRaises(AmountError):
            amount_matches("0.0000004", 0, 6)


if __name__ == "__main__":
    unittest.main()
