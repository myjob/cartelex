"""Tests for the report route sampler and scorer (no DB, no workbook)."""

import unittest

import polars as pl

from tools.report_route_check import parse_routes, sample_decisions, score


def _labels(**routes: str | None) -> pl.DataFrame:
    """Build a label frame from ``decision_id=route`` pairs."""
    return pl.DataFrame(
        {"decision_id": list(routes), "route": list(routes.values())},
        schema={"decision_id": pl.String, "route": pl.String},
    )


def _facts(**values: str | None) -> pl.DataFrame:
    """Build a fact frame from ``decision_id=value`` pairs."""
    return _labels(**values).rename({"route": "value"})


class TestParseRoutes(unittest.TestCase):
    def test_order_and_spacing_do_not_matter(self):
        self.assertEqual(parse_routes("Complaint; Notification"), parse_routes("Notification;Complaint"))

    def test_unknown_values_are_empty(self):
        for value in (None, "", " ", "NA"):
            self.assertEqual(parse_routes(value), frozenset(), repr(value))


class TestSampleDecisions(unittest.TestCase):
    def setUp(self):
        groups = {"n": "Notification", "c": "Complaint", "o": "Commission", "l": "Leniency", "m": "Notification;Complaint"}
        self.labels = _labels(**{f"{key}{i}": route for key, route in groups.items() for i in range(5)}, x1=None)
        self.corpus = set(self.labels["decision_id"]) - {"n0", "m0"}

    def test_takes_each_group_from_the_corpus_only(self):
        sample = sample_decisions(self.labels, self.corpus, per_group=4)
        self.assertEqual(len(sample), 20)
        self.assertEqual({key: sum(s[0] == key for s in sample) for key in "ncolm"}, dict.fromkeys("ncolm", 4))
        self.assertTrue(set(sample) <= self.corpus)

    def test_is_repeatable(self):
        self.assertEqual(
            sample_decisions(self.labels, self.corpus, per_group=2),
            sample_decisions(self.labels.reverse(), self.corpus, per_group=2),
        )


class TestScore(unittest.TestCase):
    def test_label_order_is_ignored(self):
        result = score(_labels(a="Notification;Complaint"), _facts(a="Complaint;Notification"))
        self.assertEqual((result.compared, result.exact, result.mismatches), (1, 1, []))

    def test_decision_without_fact_is_missing_not_wrong(self):
        result = score(_labels(a="Complaint", b="Complaint"), _facts(a="Complaint"))
        self.assertEqual((result.compared, result.missing, result.mismatches), (1, ["b"], []))

    def test_na_counts_as_a_missed_route(self):
        result = score(_labels(a="Complaint"), _facts(a="NA"))
        self.assertEqual(result.per_route["Complaint"].fn, 1)
        self.assertEqual(result.mismatches[0].actual, "NA")

    def test_wrong_route_counts_on_both_sides(self):
        result = score(_labels(a="Complaint"), _facts(a="Commission"))
        self.assertEqual((result.per_route["Complaint"].fn, result.per_route["Commission"].fp), (1, 1))

    def test_value_outside_the_vocabulary_is_a_mismatch(self):
        result = score(_labels(a="Complaint"), _facts(a="Tip-off"))
        self.assertEqual(result.exact, 0)
        self.assertEqual(result.mismatches[0].actual, "Tip-off")


if __name__ == "__main__":
    unittest.main()
