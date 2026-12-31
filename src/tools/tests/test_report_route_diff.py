"""Tests for the three-source report route comparison (no DB, no input workbook)."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

import openpyxl

from tools.report_route_diff import (
    BookEntry,
    SourceView,
    Status,
    compare,
    excerpt,
    group_by_case,
    match_book_entry,
    parse_book_entry,
    sheet_view,
    write_workbook,
)

FATTY_ACIDS = (
    "F.2 Fatty Acids Commission decision 87/1/EEC [1987] OJ L 3/17\n- Case IV/31.128\n"
    "- Report route: Commission decision of 15 January 1986 to start a proceedings on its own\ninitiative\n"
    "- Date of the decision: 2 December 1986\n- Relevant product market: notification of complaints"
)


def _entry(text: str, path: str = "F Economic landmark cases") -> BookEntry:
    """Parse a chunk that is known to hold a route."""
    entry = parse_book_entry(path, text)
    assert entry is not None
    return entry


def _view(*routes: str, evidence: str = "", dates: tuple[date, ...] = ()) -> SourceView:
    """Build the view of one source."""
    return SourceView(routes=frozenset(routes), evidence=evidence, dates=frozenset(dates))


class TestParseBookEntry(unittest.TestCase):
    def test_reads_sentence_up_to_the_next_field(self):
        entry = _entry(FATTY_ACIDS)
        self.assertEqual(
            entry.sentence, "Commission decision of 15 January 1986 to start a proceedings on its own initiative"
        )
        self.assertEqual(entry.routes, frozenset({"Commission"}))
        self.assertEqual(entry.dates, frozenset({date(1986, 1, 15)}))
        self.assertEqual((entry.decision_celex, entry.case_numbers), ("CELEX-31987D0001", ("31128",)))

    def test_wording_of_each_route(self):
        cases = {
            "Application for negative clearance submitted to the Commission by DECA": {"Notification"},
            "Complaints lodged with the Commission on 23 and 26 June 1986": {"Complaint"},
            "Christie's application for leniency": {"Leniency"},
            "Commission initiative pursuant to Article 106(3) FEU Treaty": {"Commission"},
            "Commission own initiative and subsequent notification for exemption": {"Commission", "Notification"},
            "Submissions filed to the Commission on 27 May 1974": set(),
        }
        for sentence, routes in cases.items():
            with self.subTest(sentence):
                self.assertEqual(_entry(f"Report route: {sentence} Date of the decision: x").routes, routes)

    def test_path_counts_only_if_the_text_names_no_decision_or_case(self):
        path = "F.2 Volvo/Scania Commission decision 2001/403/EC, OJ L 143/74"
        self.assertEqual(_entry("Report route: Notification", path).decision_celex, "CELEX-32001D0403")
        self.assertIsNone(_entry("- Case COMP/M.2621 - Report route: Notification", path).decision_celex)

    def test_last_decision_before_the_route_wins(self):
        text = "decision 89/205/EEC ... Commission decision 92/213/EEC - Report route: Complaint Date of the decision"
        self.assertEqual(_entry(text).decision_celex, "CELEX-31992D0213")

    def test_chunk_without_route(self):
        self.assertIsNone(parse_book_entry("x", "Case IV/31.128"))


class TestMatchBookEntry(unittest.TestCase):
    def setUp(self):
        self.tetra_pak_1 = _entry("Commission decision 88/501/EEC Case IV/31.043 Report route: Complaint")

    def test_decision_number_first(self):
        known = {"CELEX-31988D0501", "CELEX-31992D0163"}
        self.assertEqual(match_book_entry(self.tetra_pak_1, known, {"31043": known}), "CELEX-31988D0501")

    def test_same_case_with_another_decision_number_is_refused(self):
        known = {"CELEX-31992D0163"}
        self.assertIsNone(match_book_entry(self.tetra_pak_1, known, {"31043": known}))

    def test_case_number_finds_ids_without_decision_number(self):
        entry = _entry("Case COMP/38.784 Report route: Complaint")
        self.assertEqual(match_book_entry(entry, set(), {"38784": {"38784_311_12"}}), "38784_311_12")

    def test_ambiguous_case_is_not_guessed(self):
        entry = _entry("Case COMP/38.784 Report route: Complaint")
        self.assertIsNone(match_book_entry(entry, set(), {"38784": {"a", "b"}}))

    def test_misprinted_decision_number_is_corrected(self):
        entry = _entry(
            "Commission decision 72/71/EEC - Case IV/26.811 Report route: Commission decision of 9 April 1970 "
            "to start proceedings on its own initiative Date of the decision: 9 December 1971"
        )
        self.assertEqual(match_book_entry(entry, {"CELEX-31972D0021"}, {}), "CELEX-31972D0021")

    def test_entry_cut_off_from_its_heading_is_assigned(self):
        entry = _entry(
            "Report route: Notification for exemption submitted to the Commission on 2 March 1973 by "
            "Stork Roterende\nWerktuigen BV - Date of the decision: 25 July 1977"
        )
        self.assertEqual(match_book_entry(entry, {"CELEX-31977D0543"}, {}), "CELEX-31977D0543")

    def test_correction_to_an_unknown_decision_is_not_applied(self):
        entry = _entry(
            "Report route: Notification for exemption submitted to the Commission on 2 March 1973 by "
            "Stork Roterende Werktuigen BV"
        )
        self.assertIsNone(match_book_entry(entry, set(), {}))


class TestGroupByCase(unittest.TestCase):
    def test_suffix_is_not_part_of_the_case_number(self):
        self.assertEqual(group_by_case([("37792_4177_3", "IV/37792-1")]), {"37792": {"37792_4177_3"}})

    def test_decisions_of_one_case_are_grouped(self):
        rows = [("a", "IV/31043-1"), ("b", "IV/31043-2")]
        self.assertEqual(group_by_case(rows), {"31043": {"a", "b"}})


class TestCompare(unittest.TestCase):
    def test_difference_groups_sources_without_a_winner(self):
        row = compare("d", "t", decision=_view("Notification", "Complaint"), book=_view("Complaint"),
                      sheet=_view("Complaint"))
        self.assertEqual(row.status, Status.DIFFERENCE)
        self.assertEqual(row.positions, "decision: Notification;Complaint | book + sheet: Complaint")
        self.assertIn("Notification named only by decision", row.hints)

    def test_silent_source_is_not_a_difference(self):
        row = compare("d", "t", decision=_view(), book=_view("Complaint"), sheet=_view("Complaint"))
        self.assertEqual(row.status, Status.NOT_FOUND)

    def test_agreement(self):
        row = compare("d", "t", decision=_view("Complaint"), book=None, sheet=_view("Complaint"))
        self.assertEqual(row.status, Status.AGREEMENT)

    def test_nothing_to_compare(self):
        self.assertIsNone(compare("d", "t", decision=_view("Complaint"), book=None, sheet=None))
        self.assertIsNone(compare("d", "t", decision=_view(), book=_view(), sheet=None))

    def test_sheet_that_contradicts_its_own_flag(self):
        sheet = _view("Leniency").model_copy(update={"leniency_flag": False})
        row = compare("d", "t", decision=None, book=_view("Complaint"), sheet=sheet)
        self.assertTrue(any("Leniency flag is 0" in hint for hint in row.hints))

    def test_shared_date_and_opening_of_proceedings(self):
        day = date(1986, 1, 15)
        row = compare("d", "t", decision=None, sheet=_view("Commission", dates=(day,)),
                      book=_view("Commission", evidence="decision to start a proceedings", dates=(day,)))
        self.assertIn("1986-01-15 in book + sheet", row.hints)
        self.assertTrue(any("opening of proceedings" in hint for hint in row.hints))


class TestSheetView(unittest.TestCase):
    def _row(self, year: object, month: object, day: object, route: str | None = "Complaint") -> dict[str, object]:
        """Build a sheet row."""
        return {"Report Route": route, "Leniency": 0, "inv_year": year, "inv_month": month, "inv_day": day}

    def test_date_and_flag(self):
        view = sheet_view(self._row(1986, "1", "15"))
        self.assertEqual((view.dates, view.leniency_flag), (frozenset({date(1986, 1, 15)}), False))

    def test_remark_in_place_of_a_date_is_kept(self):
        view = sheet_view(self._row("Only press release available", None, None))
        self.assertEqual(view.dates, frozenset())
        self.assertIn("Only press release available", view.evidence)

    def test_no_label_is_no_entry(self):
        self.assertIsNone(sheet_view(self._row(1986, 1, 15, route=None)))


class TestExcerpt(unittest.TestCase):
    def test_centres_on_the_first_term_found(self):
        text = "a" * 900 + " complaint by Société X of 1 May 1990 " + "b" * 900
        cut = excerpt(text, ["not there", "société x"], width=100)
        self.assertIn("Société X", cut)
        self.assertLess(len(cut), 120)

    def test_falls_back_to_the_start(self):
        self.assertTrue(excerpt("start " + "a" * 900, [], width=100).startswith("start"))


class TestWriteWorkbook(unittest.TestCase):
    def test_sheets_and_literal_text(self):
        row = compare("d", "=1+1", decision=_view("Notification", evidence="=x"), book=_view("Complaint"), sheet=None)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "out.xlsx"
            write_workbook(path, [row], [_entry(FATTY_ACIDS)])
            book = openpyxl.load_workbook(path)
        self.assertEqual(book.sheetnames, ["Differences", "Route not found", "Agreements", "Book not matched"])
        self.assertEqual(book["Differences"]["B2"].value, "=1+1")
        self.assertEqual(book["Differences"]["B2"].data_type, "s")
        self.assertEqual(book["Book not matched"].max_row, 2)


if __name__ == "__main__":
    unittest.main()
