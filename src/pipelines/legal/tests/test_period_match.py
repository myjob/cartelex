"""Unit tests for :mod:`pipelines.legal.period_match` (pure, no DB)."""

import datetime
import unittest

from pipelines.legal.period_match import match_periods, period_start


class TestPeriodStart(unittest.TestCase):
    """``period_start`` reads the first day of the stored start date."""

    def test_full_date(self):
        self.assertEqual(period_start("1997-01-23 : 2002-09-12"), datetime.date(1997, 1, 23))

    def test_year_only_start_counts_from_january_first(self):
        self.assertEqual(period_start("1990 : 1994-05-28"), datetime.date(1990, 1, 1))

    def test_missing_values(self):
        for value in (None, "", "NA", "NA : 2000-08-21"):
            with self.subTest(value=value):
                self.assertIsNone(period_start(value))


class TestMatchPeriods(unittest.TestCase):
    """Starts within 12 months match; further apart they do not; a missing start is NA."""

    def test_same_start_matches(self):
        result = match_periods("2008-03-01 : 2012-04-02", "2008-03-01 : 2016-09-20")
        self.assertEqual((result.matches, result.start_gap_months), ("True", 0))

    def test_cartel_clearly_earlier_does_not_match(self):
        result = match_periods("1997-01-23 : 2002-09-12", "1999-05-06 : 2002-11-14")
        self.assertEqual((result.matches, result.start_gap_months), ("False", 27))

    def test_legal_clearly_earlier_does_not_match(self):
        result = match_periods("1998-03-10 : 2001-03-09", "1996-12-10 : 1999-01-26")
        self.assertEqual((result.matches, result.start_gap_months), ("False", -15))

    def test_eleven_months_matches_twelve_does_not(self):
        self.assertEqual(match_periods("2000-01-15 : 2001", "2000-12-15 : 2002").matches, "True")
        self.assertEqual(match_periods("2000-01-15 : 2001", "2001-01-15 : 2002").matches, "False")

    def test_partial_month_counts_completed_months(self):
        result = match_periods("2000-01-31 : 2001", "2001-01-30 : 2002")
        self.assertEqual((result.matches, result.start_gap_months), ("True", 11))

    def test_negative_gap_within_threshold_matches(self):
        result = match_periods("1990-07-01 : 1990-12-19", "1989-07-03 : 1990-12-19")
        self.assertEqual((result.matches, result.start_gap_months), ("True", -11))

    def test_missing_start_is_na(self):
        cases = [
            ("NA", "1999-05-06 : 2002-11-14"),
            ("1997-01-23 : 2002-09-12", "NA : 2000-08-21"),
            (None, "1999-05-06 : 2002-11-14"),
            ("1997-01-23 : 2002-09-12", None),
        ]
        for cartel, legal in cases:
            with self.subTest(cartel=cartel, legal=legal):
                result = match_periods(cartel, legal)
                self.assertEqual((result.matches, result.start_gap_months), ("NA", None))


if __name__ == "__main__":
    unittest.main()
