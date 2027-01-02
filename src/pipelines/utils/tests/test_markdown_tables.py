"""Unit tests for finding tables and cutting them between rows.

Run with:
    PYTHONPATH=src .venv/bin/python -m unittest pipelines.utils.tests.test_markdown_tables
"""

import unittest

from pipelines.utils.markdown_tables import segment_tables, split_table

HTML_HEADER = "<tr><td>Company</td><td>Fine</td></tr>"
HTML_ROWS = [f"<tr><td>Firm {n:02d}</td><td>{n} EUR</td></tr>" for n in range(20)]
HTML_TABLE = f"<table>{HTML_HEADER}{''.join(HTML_ROWS)}</table>"
PIPE_HEADER = "| Company | Fine |\n|---|:--|\n"
PIPE_ROWS = [f"| Firm {n:02d} | {n} EUR |" for n in range(20)]
PIPE_TABLE = PIPE_HEADER + "\n".join(PIPE_ROWS)


def _split(table: str, size: int, repeat_header: bool = True) -> list[str]:
    """Cut ``table`` measuring characters."""
    return split_table(table, size, len, repeat_header)


class SegmentTablesTests(unittest.TestCase):
    """Recognising tables inside running text."""

    def test_segments_restore_the_input(self) -> None:
        """Both table kinds are found and no character is lost."""
        text = f"Intro\n\n{HTML_TABLE}\n\nBetween\n\n{PIPE_TABLE}\nAfter"
        segments = segment_tables(text)
        self.assertEqual([s.is_table for s in segments], [False, True, False, True, False])
        self.assertEqual("".join(s.text for s in segments), text)

    def test_pipe_table_with_trailing_spaces_is_found(self) -> None:
        """Hard breaks written by the header splitter do not hide a table."""
        text = "Caption  \n" + PIPE_TABLE.replace("\n", "  \n") + "  \nAfter"
        self.assertEqual([s.is_table for s in segment_tables(text)], [False, True, False])

    def test_unclosed_and_nested_tables_are_text(self) -> None:
        """Damaged HTML is left alone."""
        for text in (
            f"a <table>{HTML_HEADER} b",
            f"a <table><tr><td>{HTML_TABLE}</td></tr></table> b",
        ):
            with self.subTest(text=text[:30]):
                segments = segment_tables(text)
                self.assertFalse(any(s.is_table for s in segments))
                self.assertEqual("".join(s.text for s in segments), text)

    def test_neighbouring_pipe_tables_are_two_tables(self) -> None:
        """The header splitter drops the blank line between two tables."""
        second = "| Year | Price |\n| --- | --- |\n| 1999 | 5 |"
        text = f"{PIPE_TABLE}  \n{second}"
        segments = segment_tables(text)
        self.assertEqual([s.text for s in segments if s.is_table], [PIPE_TABLE + "  ", second])
        self.assertEqual("".join(s.text for s in segments), text)

    def test_row_of_single_dashes_is_data(self) -> None:
        """Cells holding ``-`` for "none" do not start a new table."""
        text = PIPE_HEADER + "| Firm A | 1 |\n| - | - |\n| Firm B | 2 |"
        self.assertEqual([s.text for s in segment_tables(text)], [text])

    def test_pipe_lines_without_separator_are_text(self) -> None:
        """A line with pipes alone is no table."""
        self.assertFalse(any(s.is_table for s in segment_tables("| a | b |\n| c | d |")))


class SplitTableTests(unittest.TestCase):
    """Cutting between rows."""

    def test_html_table_is_cut_between_rows_with_header(self) -> None:
        """Every part is a complete table with the header row."""
        parts = _split(HTML_TABLE, 200)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part), 200)
            self.assertTrue(part.startswith("<table>"))
            self.assertTrue(part.endswith("</table>"))
            self.assertEqual(part.count(HTML_HEADER), 1)
        for row in HTML_ROWS:
            self.assertEqual(sum(part.count(row) for part in parts), 1)

    def test_thead_is_the_header(self) -> None:
        """All rows of ``<thead>`` are repeated."""
        head = "<tr><th>A</th></tr><tr><th>B</th></tr>"
        table = f"<table><thead>{head}</thead><tbody>{''.join(HTML_ROWS)}</tbody></table>"
        parts = _split(table, 250)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertIn(head, part)

    def test_pipe_table_repeats_header_and_separator(self) -> None:
        """Every part is a complete pipe table."""
        parts = _split(PIPE_TABLE, 120)
        self.assertGreater(len(parts), 1)
        for part in parts:
            self.assertLessEqual(len(part), 120)
            self.assertTrue(part.startswith(PIPE_HEADER))
        for row in PIPE_ROWS:
            self.assertEqual(sum(part.count(row) for part in parts), 1)

    def test_rows_mode_adds_nothing(self) -> None:
        """Without repetition the parts join back to the table."""
        for table in (HTML_TABLE, PIPE_TABLE):
            with self.subTest(table=table[:8]):
                parts = _split(table, 150, repeat_header=False)
                self.assertGreater(len(parts), 1)
                self.assertEqual("".join(parts), table)

    def test_rowspan_group_stays_together(self) -> None:
        """Rows under one spanning cell are not separated."""
        group = (
            '<tr><td rowspan="3">G</td><td>1</td></tr>'
            "<tr><td>2</td></tr><tr><td>3</td></tr>"
        )
        table = f"<table>{HTML_HEADER}{''.join(HTML_ROWS[:3])}{group}{HTML_ROWS[4]}</table>"
        self.assertEqual(sum(group in part for part in _split(table, 220)), 1)

    def test_oversized_rowspan_group_falls_back_to_rows(self) -> None:
        """A group above the limit, or a span past the end, still splits."""
        rows = [*HTML_ROWS[:-1], '<tr><td rowspan="99">last</td></tr>']
        rows[0] = '<tr><td rowspan="19">all</td><td>0</td></tr>'
        table = f"<table>{HTML_HEADER}{''.join(rows)}</table>"
        parts = _split(table, 200)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(len(part) <= 200 for part in parts))
        for row in rows:
            self.assertEqual(sum(part.count(row) for part in parts), 1)

    def test_long_header_is_not_repeated(self) -> None:
        """A header above half the limit would leave no room for data."""
        header = f"<tr><td>{'h' * 120}</td></tr>"
        parts = _split(f"<table>{header}{''.join(HTML_ROWS)}</table>", 200)
        self.assertGreater(len(parts), 1)
        self.assertEqual(sum(part.count(header) for part in parts), 1)

    def test_first_row_spanning_many_rows_is_no_header(self) -> None:
        """Data rows under one spanning cell are not repeated as a header."""
        rows = ['<tr><td rowspan="5">E3</td><td>0</td></tr>', *HTML_ROWS[1:]]
        parts = _split(f"<table>{''.join(rows)}</table>", 450)
        self.assertGreater(len(parts), 1)
        for row in rows:
            self.assertEqual(sum(part.count(row) for part in parts), 1)

    def test_oversized_row_is_its_own_part(self) -> None:
        """Only the long row exceeds the limit."""
        long_row = f"<tr><td>{'x' * 300}</td></tr>"
        table = f"<table>{HTML_HEADER}{HTML_ROWS[0]}{long_row}{HTML_ROWS[1]}</table>"
        parts = _split(table, 200)
        self.assertEqual([part for part in parts if len(part) > 200], [long_row])

    def test_table_without_rows_is_returned_unchanged(self) -> None:
        """There is nothing to cut at."""
        table = f"<table>{'x' * 300}</table>"
        self.assertEqual(_split(table, 200), [table])


if __name__ == "__main__":
    unittest.main()
