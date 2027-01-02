"""Tests for the LLM benchmark report."""

import json
import tempfile
import unittest
from pathlib import Path

import polars as pl

from pipelines.legal.human_index_recon import HumanIndexRow
from tools.llm_benchmark import BenchPair, RunRecord, StoredFact
from tools.llm_benchmark_report import (
    SUMMARY_FILE,
    WORKBOOK_FILE,
    accuracy_rows,
    accuracy_summary,
    model_summary,
    write_report,
)

FACT = "case_commissioner"
STRUCTS = {FACT: {"output_schema": "", "output_type": "str"}}


def _json(value: str) -> str:
    """Return a single-value fact as JSON rows."""
    return json.dumps([{"value": value}])


def _run(celex_id: str, value: str | None, pass_no: int = 1, model: str = "new", **extra) -> RunRecord:
    """Build a record; without a value it is a timeout."""
    outcome = {"error": "LMTimeoutError: x"} if value is None else {"value_md": value, "value_json": _json(value)}
    return RunRecord(
        model=model, pass_no=pass_no, celex_id=celex_id, fact=FACT, llm_calls=1,
        llm_seconds=2.0, prompt_sha="p", **outcome, **extra,
    )


class ReportTest(unittest.TestCase):
    """Three decisions: both right, only stored right, candidate timed out."""

    def setUp(self):
        """Create the sample, the human index and the runs."""
        self.human = {
            c: HumanIndexRow(celex_id=c, source_row=2, responsible_commissioner="Monti") for c in "ABC"
        }
        stored = StoredFact(value_md="Mario Monti", value_json=_json("Mario Monti"), comparable=True)
        self.pairs = [
            BenchPair(celex_id=c, fact=FACT, sample="gold", band="S", stored=stored, repeat=True, control=True)
            for c in "ABC"
        ]
        self.results = [
            _run("A", "Mario MONTI"), _run("B", "Neelie Kroes"), _run("C", None),
            _run("A", "Mario Monti", pass_no=2), _run("B", "NA", pass_no=2),
        ]
        self.index = {(r.pass_no, r.celex_id, r.fact): r for r in self.results}

    def test_accuracy_counts_errors_as_wrong(self):
        """A timeout stays in the denominator."""
        rows = pl.DataFrame(accuracy_rows(self.pairs, self.human, self.index), infer_schema_length=None)
        total = accuracy_summary(rows, "target").filter(pl.col("target") == "all").to_dicts()[0]
        self.assertEqual(total["n"], 3)
        self.assertEqual(total["stored_correct"], 1.0)
        self.assertEqual(total["candidate_correct"], 0.333)
        self.assertEqual(total["only_stored_correct"], 2)

    def test_blank_human_cell_is_left_out(self):
        """Without a human value there is nothing to score."""
        self.human["A"] = HumanIndexRow(celex_id="A", source_row=2)
        self.assertEqual({r["celex_id"] for r in accuracy_rows(self.pairs, self.human, self.index)}, {"B", "C"})

    def test_model_summary(self):
        """Timeouts are counted and case does not break a repeat."""
        row = model_summary("new", self.index, STRUCTS)
        self.assertEqual((row["errors"], row["timeouts"], row["repeat_pairs"]), (1, 1, 2))
        self.assertEqual(row["repeat_same_value"], 0.5)
        self.assertEqual(row["sec_median"], 2.0)

    def test_files_are_written(self):
        """The workbook and the summary exist, also with a missing control run."""
        with tempfile.TemporaryDirectory() as name:
            write_report(Path(name), self.pairs, self.results, self.human, STRUCTS, "new", "old")
            self.assertTrue((Path(name) / WORKBOOK_FILE).exists())
            self.assertIn("accuracy_by_target", (Path(name) / SUMMARY_FILE).read_text())


if __name__ == "__main__":
    unittest.main()
