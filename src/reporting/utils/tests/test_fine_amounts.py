"""Unit tests for the fine amount parser (pure, no DB).

The amount strings are verbatim from the ``fines`` facts of the corpus.
"""

import unittest
from decimal import Decimal

from reporting.utils.fine_amounts import parse_amount, summarise_fines


def _rows(*amounts: str) -> list[dict[str, str]]:
    """Build ``fines`` rows, one company per amount."""
    return [{"company": f"C{i}", "amount": a} for i, a in enumerate(amounts)]


class TestParseAmount(unittest.TestCase):
    """Amount strings to value and currency."""

    def test_amount_shapes(self) -> None:
        """Grouping, decimals, scale words, number words and currencies."""
        cases = {
            "EUR 3.400.000": ("3400000", "EUR"),
            "12 724 000": ("12724000", None),
            "1818 000": ("1818000", None),
            "156000": ("156000", None),
            "EUR 100.80 million": ("100800000", "EUR"),
            "ECU 39,6 million": ("39600000", "ECU"),
            "3 million ECU": ("3000000", "ECU"),
            "EUR 4 m": ("4000000", "EUR"),
            "9.9millioneuros": ("9900000", "EUR"),
            "€9million": ("9000000", "EUR"),
            "EUR 1,234,000": ("1234000", "EUR"),
            "3.26": ("3.26", None),
            "0": ("0", None),
            "fifty thousand invoice units": ("50000", "UA"),
            "one million ECU": ("1000000", "ECU"),
            "eight million euros": ("8000000", "EUR"),
            "20 000 European units of account": ("20000", "UA"),
            "FF 30 946·90": ("30946.90", "FRF"),
            "PLN 33 000 000": ("33000000", "PLN"),
            "256 200 German marks": ("256200", "DEM"),
        }
        for text, (value, currency) in cases.items():
            with self.subTest(text=text):
                parsed = parse_amount(text)
                self.assertEqual((parsed.value, parsed.currency), (Decimal(value), currency))

    def test_first_stated_currency_wins(self) -> None:
        """An amount given in two currencies counts once, in the first."""
        for text, value, currency in (
            ("9 000 ECU or 20 000 German marks", "9000", "ECU"),
            ("5 000 units of account, that is 27 770 French francs", "5000", "UA"),
            ("300 000 units of account (three hundred thousand) being 1 098 000 Deutsche Mark", "300000", "UA"),
            ("100 000 ECU (DM 207 000)", "100000", "ECU"),
            ("60 000 (sixty thousand) units of account, or 219 600 Deutsche Marks", "60000", "UA"),
        ):
            with self.subTest(text=text):
                parsed = parse_amount(text)
                self.assertEqual((parsed.value, parsed.currency), (Decimal(value), currency))

    def test_unreadable_amounts_have_no_value(self) -> None:
        """OCR damage and prose are never turned into a number."""
        for text in ("1 00o ooo", "Apple Inc.", "", "NA", "Article 5 of Regulation No 1/2003"):
            with self.subTest(text=text):
                self.assertIsNone(parse_amount(text).value)

    def test_penalties(self) -> None:
        """Per-day and percentage amounts are penalties, not fines."""
        for text in ("1000 ECU per day", "5% of daily turnover"):
            with self.subTest(text=text):
                self.assertTrue(parse_amount(text).is_penalty)


class TestSummariseFines(unittest.TestCase):
    """Rows of one decision to the report columns."""

    def test_repeated_amounts_give_two_sums(self) -> None:
        """A repeated amount separates the two totals."""
        s = summarise_fines(_rows("EUR 10 000", "EUR 10 000", "EUR 5 000", "0"))
        self.assertEqual((s.min_fine, s.max_fine), (5000, 10000))
        self.assertEqual((s.sum_fines_all_rows, s.sum_fines_distinct), (25000, 15000))
        self.assertTrue(s.fines_sums_differ)
        self.assertEqual(s.fines_currency, "EUR")

    def test_different_amounts_agree(self) -> None:
        """Without repeats both totals are equal."""
        s = summarise_fines(_rows("ECU 2 000", "ECU 3 000"))
        self.assertFalse(s.fines_sums_differ)
        self.assertIsNone(s.fines_note)

    def test_unreadable_amount_blanks_all_totals(self) -> None:
        """A partial sum would look complete, so there is none."""
        s = summarise_fines(_rows("EUR 10 000", "1 00o ooo"))
        self.assertIsNone(s.max_fine)
        self.assertIsNone(s.sum_fines_all_rows)
        self.assertIsNone(s.fines_sums_differ)
        self.assertIn("1 00o ooo", s.fines_note or "")

    def test_mixed_currencies_blank_all_totals(self) -> None:
        """Amounts in two currencies are not added."""
        s = summarise_fines(_rows("EUR 10 000", "PLN 20 000"))
        self.assertIsNone(s.sum_fines_all_rows)
        self.assertIn("mixed currencies", s.fines_note or "")

    def test_missing_currency_on_some_rows(self) -> None:
        """Rows without a currency take the one the others state."""
        s = summarise_fines(_rows("EUR 10 000", "20 000"))
        self.assertEqual((s.sum_fines_all_rows, s.fines_currency), (30000, "EUR"))
        self.assertIn("currency missing", s.fines_note or "")

    def test_small_amount_is_kept_and_flagged(self) -> None:
        """A bare 3.26 is not scaled to millions."""
        s = summarise_fines(_rows("3.26", "1.11"))
        self.assertEqual((s.max_fine, s.fines_currency), (3.26, "unknown"))
        self.assertIn("unit missing?", s.fines_note or "")

    def test_penalties_are_excluded_and_named(self) -> None:
        """A penalty is left out of the totals."""
        s = summarise_fines(_rows("ECU 5 000", "1000 ECU per day"))
        self.assertEqual(s.sum_fines_all_rows, 5000)
        self.assertIn("1000 ECU per day", s.fines_note or "")
        only = summarise_fines(_rows("1000 ECU per day"))
        self.assertIsNone(only.sum_fines_all_rows)

    def test_no_fine_and_empty(self) -> None:
        """No fine imposed is 0; an empty fact is unknown."""
        none = summarise_fines([{"fine_status": "no_fine_imposed", "basis": "no_infringement"}])
        self.assertEqual((none.min_fine, none.max_fine, none.sum_fines_all_rows), (None, 0, 0))
        self.assertIsNone(summarise_fines([]).max_fine)

    def test_row_without_amount(self) -> None:
        """A row lacking the amount key counts as unreadable."""
        s = summarise_fines([{"company": "A"}])
        self.assertIsNone(s.max_fine)
        self.assertIn("no amount", s.fines_note or "")


if __name__ == "__main__":
    unittest.main()
