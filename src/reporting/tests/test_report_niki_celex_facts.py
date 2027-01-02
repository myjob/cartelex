"""Unit tests for the Niki report (DB fetches mocked, real workbooks)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import polars as pl
import xlsxwriter
from polars.testing import assert_frame_equal

from reporting import report_eddy_celex_facts as eddy
from reporting import report_niki_celex_facts as niki
from reporting.niki_column_dictionary import CLEAN_DOCS, human_doc
from reporting.tests.test_report_eddy_celex_facts import _decisions, _facts, _lineage, _manifest


def _json_facts(decision_id: str = "D1", **facts: object) -> pl.DataFrame:
    """One decision of the 'Facts (json)' sheet."""
    return pl.DataFrame({"celex_id": [decision_id]} | {k: [json.dumps(v)] for k, v in facts.items()})


def _human(ids: list[str], **values: list[str | None]) -> pl.DataFrame:
    """A human sheet with every requested column."""
    empty = pl.Series([None] * len(ids), dtype=pl.String)
    return pl.DataFrame({"celex": ids} | {c: values.get(c, empty) for c in niki.HUMAN_COLUMNS})


class TestCleanFacts(unittest.TestCase):
    """JSON facts to clean columns."""

    def test_values(self) -> None:
        """Names, numbers and true companies only."""
        row = niki.build_clean_facts(_json_facts(
            companies_investigated=[{"companies": "A; B plc"}, {"company": "C"}, {"company": "C"}],
            number_undertaking=[{"number_undertaking": 10}],
            recitals_max=[{"recitals_max": 88, "recitals_found": 82, "status": "confident"}],
            law_article_operative=[{"law_article": "Article 101"}, {"law_article": "Article 90"}],
            company_recidivism=[{"company": "A", "recidivism": "True"}, {"companies": "B", "recidivism": "NA"},
                                {"company": "C", "recidivism": "False"}],
            fines=[{"company": "A", "amount": "3 million ECU"}])).row(0, named=True)
        self.assertEqual(row["companies_investigated_clean"], "A, B plc; C")
        self.assertEqual(row["number_undertaking_clean"], 10)
        self.assertEqual((row["recitals_max_clean"], row["recitals_found_clean"]), (88, 82))
        self.assertEqual(row["law_article_operative_clean"], "101; 90")
        self.assertEqual(row["company_recidivism_clean"], "A")
        self.assertEqual((row["min_fine"], row["max_fine"], row["fines_currency"]), (3e6, 3e6, "ECU"))

    def test_missing_and_broken_facts_are_blank(self) -> None:
        """Absent facts and truncated JSON give blanks, the latter with a log line."""
        with self.assertLogs(niki.log, "WARNING") as logs:
            row = niki.build_clean_facts(
                pl.DataFrame({"celex_id": ["D1"], "fines": ['[{"company": "A", "amo']})).row(0, named=True)
        self.assertIn("D1", logs.output[0])
        self.assertEqual({v for k, v in row.items() if k != "decision_id"}, {None})


class TestHumanSheet(unittest.TestCase):
    """Reading the human case sheet."""

    def _read(self, frame: pl.DataFrame) -> pl.DataFrame:
        """Round-trip a frame through a workbook."""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "human.xlsx"
            frame.write_excel(path)
            return niki.read_human_sheet(path)

    def test_types(self) -> None:
        """Numbers become numbers, codes and mixed columns stay text."""
        out = self._read(_human(["A", "B"], Points=["82", "\u2026"], nace_code=["01.10", "10.10"],
                                Sub_Classification_AG=["4.0999999999999996", "4.2 !!!"]))
        self.assertEqual(out["Points"].to_list(), [82, None])
        self.assertEqual(out["nace_code"].to_list(), ["01.10", "10.10"])
        self.assertEqual(out["Sub_Classification_AG"].to_list(), ["4.1", "4.2 !!!"])

    def test_conduct_flags_are_independent_numbers(self) -> None:
        """A decision can carry several natures of conduct; an unfilled flag stays blank."""
        out = self._read(_human(["A", "B"], Horizontal=["1", None], Dominance=["1", None],
                                Member_State_AG=["0", "1"]))
        self.assertEqual(out["Horizontal"].to_list(), [1, None])
        self.assertEqual(out["Dominance"].to_list(), [1, None])
        self.assertEqual(out["Member_State_AG"].to_list(), [0, 1])

    def test_repeated_id_uses_first_row(self) -> None:
        """A repeated celex never multiplies report rows."""
        with self.assertLogs(niki.log, "WARNING"):
            out = self._read(_human(["A", "A"], Points=["1", "2"]))
        self.assertEqual(out["Points"].to_list(), [1])

    def test_missing_column_is_named(self) -> None:
        """A sheet without a requested column is rejected."""
        with self.assertRaisesRegex(ValueError, "Treaty"):
            self._read(_human(["A"]).drop("Treaty"))


class TestAssembleSheet(unittest.TestCase):
    """Joining the parts."""

    def test_order_and_rename(self) -> None:
        """Base, clean, human, raw facts; a case-only clash is renamed."""
        extended = pl.DataFrame({"decision_id": ["D1", "D2", "D1"], "fines": ["x", "y", "x"]})
        sheet, names = niki.assemble_sheet(
            extended, pl.DataFrame({"decision_id": ["D1"], "max_fine": [5.0]}),
            pl.DataFrame({"decision_id": ["D1"], "Fines": [7]}), n_base=1)
        self.assertEqual(sheet.columns, ["decision_id", "max_fine", "Fines_sheet", "fines"])
        self.assertEqual(sheet["Fines_sheet"].to_list(), [7, None, 7])
        self.assertEqual(names, {"Fines_sheet": "Fines"})

    def test_member_flag_is_reported_as_member(self) -> None:
        """Member_State_AG gets the short header, and its description names the sheet column."""
        sheet, names = niki.assemble_sheet(
            pl.DataFrame({"decision_id": ["D1"]}),
            pl.DataFrame({"decision_id": ["D1"], "max_fine": [5.0]}),
            pl.DataFrame({"decision_id": ["D1"], "Member_State_AG": [1]}), n_base=1)
        self.assertEqual(sheet["Member"].to_list(), [1])
        self.assertEqual(names, {"Member": "Member_State_AG"})
        doc = human_doc("Member_State_AG", "Member")
        self.assertIn("Member_State_AG", doc.source)
        self.assertNotIn("differ only in case", doc.function)

    def test_other_clash_raises(self) -> None:
        """A clash between manifest and clean columns stops the run."""
        with self.assertRaisesRegex(ValueError, "MAX_fine"):
            niki.assemble_sheet(pl.DataFrame({"decision_id": ["D1"], "MAX_fine": ["x"]}),
                                pl.DataFrame({"decision_id": ["D1"], "max_fine": [5.0]}),
                                pl.DataFrame({"decision_id": ["D1"], "Fines": [7]}), n_base=1)


class TestBuildReport(unittest.TestCase):
    """End to end on top of a real eddy workbook (its DB fetches mocked)."""

    def setUp(self) -> None:
        """Write the facts, human and eddy workbooks."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.decision_id = _facts()["celex_id"][0]
        self.facts_path, self.human_path = self.dir / "facts.xlsx", self.dir / "human.xlsx"
        self._write_facts(self.facts_path, _facts())
        _human([self.decision_id], Fines=["9000"]).write_excel(self.human_path)
        manifest_path = self.dir / "filtered_final_manifest.xlsx"
        manifest_path.touch()
        with patch.object(eddy, "read_manifest", return_value=_manifest()), \
                patch.object(eddy, "fetch_row_lineage", return_value=_lineage()), \
                patch.object(eddy, "fetch_decision_status", return_value=_decisions()):
            self.eddy_path = eddy.build_report(eddy.EddyReportInputs(
                manifest_path=manifest_path, facts_report_path=self.facts_path,
                output_dir=self.dir / "out"), MagicMock())

    def _write_facts(self, path: Path, markdown: pl.DataFrame) -> None:
        """Write a facts report with the sheets the report reads."""
        workbook = xlsxwriter.Workbook(str(path))
        markdown.write_excel(workbook, worksheet=eddy.FACTS_SHEET)
        _json_facts(self.decision_id, fines=[{"company": "A", "amount": "EUR 9 000"}]).write_excel(
            workbook, worksheet=niki.JSON_SHEET)
        pl.DataFrame({"name": ["fines"], "question": ["List all fines"]}).write_excel(
            workbook, worksheet=niki.FACT_NAMES_SHEET)
        workbook.close()

    def _build(self, facts_path: Path) -> Path:
        """Build the report on the eddy workbook of this test."""
        return niki.build_report(niki.NikiReportInputs(
            eddy_report_path=self.eddy_path, facts_report_path=facts_path,
            human_path=self.human_path, output_dir=self.dir / "out"))

    def test_extends_the_eddy_workbook(self) -> None:
        """Eddy's sheets are kept, columns are added and all are described."""
        with patch.object(niki, "make_engine", side_effect=AssertionError("no database")):
            path = self._build(self.facts_path)
        self.assertTrue(path.name.startswith(niki.OUTPUT_PREFIX))
        old = pl.read_excel(self.eddy_path, sheet_id=0, engine="openpyxl", infer_schema_length=None)
        new = pl.read_excel(path, sheet_id=0, engine="openpyxl", infer_schema_length=None)
        main, dictionary = new.pop(eddy.SHEET_MANIFEST), new.pop(niki.SHEET_DICTIONARY)
        assert_frame_equal(main.select(old[eddy.SHEET_MANIFEST].columns), old.pop(eddy.SHEET_MANIFEST))
        self.assertEqual(list(new), list(old))
        for name, frame in old.items():
            assert_frame_equal(new[name], frame)
        self.assertEqual(sorted(dictionary["column"]), sorted(main.columns))
        self.assertEqual(dictionary["source"].null_count() + dictionary["function"].null_count(), 0)
        start = main.columns.index("Nature of Conduct")
        self.assertEqual(main.columns[start + 1:start + 8], [
            "Horizontal", "Vertical", "Licensing", "JV", "Dominance", "Member", "Procedural"])
        hit = main.filter(pl.col("decision_id") == self.decision_id)
        self.assertEqual(hit["sum_fines_all_rows"][0], 9000)

    def test_other_facts_report_is_rejected(self) -> None:
        """Changed values, decisions or fact names mean another run."""
        facts = _facts()
        variants = {
            "different values": facts.with_columns(pl.lit("changed").alias(facts.columns[1])),
            "different processed decisions": facts.slice(1),
            "different fact names": facts.with_columns(pl.lit("x").alias("new_fact")),
        }
        for message, frame in variants.items():
            with self.subTest(message=message):
                path = self.dir / "other.xlsx"
                self._write_facts(path, frame)
                with self.assertRaisesRegex(ValueError, message):
                    self._build(path)

    def test_facts_report_is_not_an_eddy_report(self) -> None:
        """A workbook without the eddy sheets is rejected."""
        with self.assertRaisesRegex(ValueError, "filtered_manifest"):
            niki.read_eddy_report(self.facts_path)

    def test_resolve_reports(self) -> None:
        """An eddy report needs its facts report; without one it is built."""
        given = (self.eddy_path, self.facts_path)
        self.assertEqual(niki.resolve_reports(*given, self.dir), given)
        with self.assertRaisesRegex(ValueError, "--facts-report"):
            niki.resolve_reports(self.eddy_path, None, self.dir)
        with patch.object(niki, "make_engine") as engine, \
                patch.object(niki.settings, "REPORT_EDDY_MANIFEST_PATH", str(self.human_path)), \
                patch.object(eddy, "build_report", return_value=self.eddy_path):
            self.assertEqual(niki.resolve_reports(None, self.facts_path, self.dir), given)
        engine.return_value.dispose.assert_called_once()

    def test_dictionary_matches_clean_columns(self) -> None:
        """The descriptions and the computed columns are the same set, in order."""
        self.assertEqual(list(CLEAN_DOCS), list(niki._CLEAN_SCHEMA)[1:])


if __name__ == "__main__":
    unittest.main()
