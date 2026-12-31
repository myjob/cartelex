"""Unit tests for the deterministic no-fine decision of the ``fines`` fact (#160)."""

import re
import unittest

from config.settings import settings
from pipelines.legal.fine_status import (
    NoFineBasis,
    NoFineImposed,
    decide_no_fine,
    infringement_is_false,
)


class TestDecideNoFine(unittest.TestCase):
    """Only evidence, never the model, decides "no fine imposed"."""

    def test_false_infringement_gives_no_infringement(self):
        """An infringement value of False decides regardless of the rest."""
        for value in ("False", " false ", "FALSE"):
            for empty, wording in ((True, True), (False, True), (True, False)):
                result = decide_no_fine(value, extraction_empty=empty, has_fine_wording=wording)
                self.assertEqual(result.basis, NoFineBasis.NO_INFRINGEMENT, value)

    def test_na_or_missing_infringement_never_no_infringement(self):
        """NA, missing, True or malformed values do not count as False."""
        for value in ("NA", None, "", "True", "| company | fine_amount |"):
            self.assertFalse(infringement_is_false(value), value)
            self.assertIsNone(
                decide_no_fine(value, extraction_empty=False, has_fine_wording=True), value
            )

    def test_empty_extraction_without_wording_gives_no_fine_wording(self):
        """Nothing extracted and no fine wording in the text."""
        result = decide_no_fine("True", extraction_empty=True, has_fine_wording=False)
        self.assertEqual(result.basis, NoFineBasis.NO_FINE_WORDING)

    def test_empty_extraction_with_wording_returns_none(self):
        """Fine wording present: an empty extraction stays "not found"."""
        self.assertIsNone(decide_no_fine("True", extraction_empty=True, has_fine_wording=True))

    def test_non_empty_extraction_returns_none(self):
        """Extracted fines are never overruled."""
        self.assertIsNone(decide_no_fine("NA", extraction_empty=False, has_fine_wording=False))

    def test_row_dump_shape(self):
        """The stored row carries the status and the basis, nothing else."""
        row = NoFineImposed(basis=NoFineBasis.NO_INFRINGEMENT).model_dump(mode="json")
        self.assertEqual(row, {"fine_status": "no_fine_imposed", "basis": "no_infringement"})


class TestFineWordingRegex(unittest.TestCase):
    """The regex runs in PostgreSQL (ARE) and in Python alike."""

    def test_regex_matches_old_and_new_phrasings(self):
        """Old ECU / unit-of-account and current EUR phrasings are found."""
        for text in (
            "a fine of 100 000 units of account is imposed",
            "The following fines are hereby imposed",
            "fines of ECU 2 000 000",
            "a periodic penalty payment of EUR 500 per day",
            "The amount of the fine shall be",
        ):
            self.assertTrue(re.search(settings.FINE_WORDING_REGEX, text), text)

    def test_regex_ignores_unrelated_text(self):
        """Words merely containing "fine" do not match."""
        for text in (
            "the Commission defines the relevant market",
            "no fine is appropriate in this case",
            "refined sugar",
        ):
            self.assertFalse(re.search(settings.FINE_WORDING_REGEX, text), text)

    def test_regex_has_one_capture_group(self):
        """select_regex_matches returns the first capture group."""
        self.assertEqual(re.compile(settings.FINE_WORDING_REGEX).groups, 1)

    def test_regex_has_no_large_bounded_repetition(self):
        """PostgreSQL rejects {n,m} repetition counts above 255."""
        for low, high in re.findall(r"\{(\d+),(\d*)\}", settings.FINE_WORDING_REGEX):
            self.assertLessEqual(int(high or low), 255)


if __name__ == "__main__":
    unittest.main()
