"""Tests for the LLM benchmark logic."""

import json
import unittest

from pipelines.legal.human_index_recon import HumanIndexRow, ReconStatus, ReconTarget
from tools.llm_benchmark import (
    StoredFact,
    boolean_violation,
    canonical_value,
    is_correct,
    is_scorable,
    leading_values,
    mcnemar_exact,
    sample_pairs,
    schema_violation,
    score_target,
    set_f1,
)

INFRINGEMENT = "case_commission_infringement"


def _stored(value: str, comparable: bool = True) -> StoredFact:
    """Build a stored single-value fact."""
    return StoredFact(
        value_md=value, value_json=json.dumps([{"value": value}]), comparable=comparable
    )


class CanonicalValueTest(unittest.TestCase):
    """Format noise is ignored, real differences are not."""

    def test_ignores_key_name_case_order_and_duplicates(self):
        """Same content in another shape is the same value."""
        left = json.dumps([{"value": "Price Fixing."}, {"value": "quotas"}])
        right = json.dumps([{"fact": "quotas"}, {"fact": "price  fixing"}, {"fact": "quotas"}])
        self.assertEqual(canonical_value(left), canonical_value(right))

    def test_empty_equals_na(self):
        """All spellings of 'nothing found' are equal."""
        for value in (None, "[]", '[{"x": "NA"}]', '[{"a": "NA", "b": null}]', '"[]"'):
            self.assertEqual(canonical_value(value), ("na",), value)

    def test_single_key_list_equals_rows(self):
        """A list in one row equals one row per entry."""
        self.assertEqual(
            canonical_value('[{"country": ["France", "Italy"]}]'),
            canonical_value('[{"country": "Italy"}, {"country": "France"}]'),
        )

    def test_real_difference(self):
        """Other content differs, including in a multi-key row."""
        self.assertNotEqual(
            canonical_value('[{"company": "A", "amount": "1"}]'),
            canonical_value('[{"company": "A", "amount": "2"}]'),
        )

    def test_double_encoded_json_and_multibyte(self):
        """JSON text inside a JSON string is decoded."""
        inner = json.dumps([{"company": "Españá"}])
        self.assertEqual(canonical_value(json.dumps(inner)), canonical_value(inner))


class ContractTest(unittest.TestCase):
    """Key and vocabulary checks."""

    def test_schema(self):
        """The expected keys depend on output type and schema."""
        self.assertFalse(schema_violation('[{"value": "x"}]', "f", "", "str"))
        self.assertTrue(schema_violation('[{"f": "x"}]', "f", "", "str"))
        self.assertFalse(schema_violation('[{"f": "x"}]', "f", "", "dict"))
        self.assertFalse(schema_violation('[{"company": "x", "amount": 1}]', "f", "company, amount", "dict"))
        self.assertTrue(schema_violation('[{"company": "x"}]', "f", "company, amount", "dict"))
        self.assertFalse(schema_violation("[]", "f", "company", "dict"))

    def test_boolean(self):
        """Only the exact strings True, False and NA are allowed."""
        self.assertFalse(boolean_violation('[{"x": "True"}]', INFRINGEMENT))
        self.assertTrue(boolean_violation('[{"x": true}]', INFRINGEMENT))
        self.assertTrue(boolean_violation('[{"x": "Yes"}]', INFRINGEMENT))
        self.assertFalse(boolean_violation('[{"x": "Yes"}]', "products"))


class MetricTest(unittest.TestCase):
    """Statistics."""

    def test_mcnemar(self):
        """Known values, including the case without discordant pairs."""
        self.assertEqual(mcnemar_exact(0, 0), 1.0)
        self.assertAlmostEqual(mcnemar_exact(0, 6), 0.03125)
        self.assertEqual(mcnemar_exact(4, 4), 1.0)

    def test_f1_and_leading_values(self):
        """Overlap of the first column."""
        names = leading_values('[{"company": "A", "amount": "1"}, {"company": "B", "amount": "NA"}]')
        self.assertEqual(names, {"a", "b"})
        self.assertAlmostEqual(set_f1(names, {"a"}), 2 / 3)
        self.assertEqual(set_f1(set(), set()), 1.0)


class ScoreTest(unittest.TestCase):
    """Scoring against the human index."""

    def test_firms_and_blank_human_cell(self):
        """A match is correct; a blank human cell is not scorable."""
        roster = json.dumps([{"companies": "Hoffmann-La Roche", "location": "NA"}])
        row = HumanIndexRow(celex_id="1", source_row=2, firms="Hoffmann-La Roche")
        status = score_target(row, ReconTarget.FIRMS, {"companies_investigated": ("", roster)}).status
        self.assertTrue(is_scorable(status) and is_correct(status))
        blank = HumanIndexRow(celex_id="1", source_row=2)
        status = score_target(blank, ReconTarget.FIRMS, {"companies_investigated": ("", roster)}).status
        self.assertEqual(status, ReconStatus.HUMAN_BLANK)
        self.assertFalse(is_scorable(status))


class SampleTest(unittest.TestCase):
    """The sample is balanced, reproducible and honours comparability."""

    def setUp(self):
        """Create thirty decisions with one gold and one breadth fact."""
        ids = [f"D{i}" for i in range(30)]
        self.human = {
            c: HumanIndexRow(celex_id=c, source_row=2, firms="Alpha") for c in ids
        }
        roster = json.dumps([{"companies": "Alpha", "location": "NA"}])
        self.stored = {
            c: {
                "companies_investigated": StoredFact(
                    value_md="Alpha", value_json=roster, comparable=i != 0
                ),
                "products": _stored("vitamins", comparable=False),
            }
            for i, c in enumerate(ids)
        }
        self.bands = {c: "SML"[i % 3] for i, c in enumerate(ids)}

    def _draw(self) -> list:
        """Draw nine gold and three breadth decisions."""
        return sample_pairs(
            self.human, self.stored, self.bands, ["products"], seed=11,
            gold_decisions=9, breadth_decisions=3, repeats=6, controls=4,
        )

    def test_sample(self):
        """Counts, band balance, nesting of the subsets and determinism."""
        pairs = self._draw()
        gold = [p for p in pairs if p.sample == "gold"]
        self.assertEqual(len(gold), 9)
        self.assertEqual({b: sum(p.band == b for p in gold) for b in "SML"}, {"S": 3, "M": 3, "L": 3})
        self.assertEqual(sum(p.sample == "breadth" for p in pairs), 3)
        self.assertNotIn("D0", {p.celex_id for p in gold})
        self.assertEqual(sum(p.repeat for p in pairs), 6)
        self.assertEqual(sum(p.control for p in pairs), 4)
        self.assertTrue(all(p.repeat for p in pairs if p.control))
        self.assertEqual(pairs, self._draw())


if __name__ == "__main__":
    unittest.main()
