"""Find HTML and pipe tables in Markdown and cut large ones between rows."""

import re
from typing import Callable

from pydantic import BaseModel, Field

_TABLE_TAG = re.compile(r"<table\b|</table\s*>", re.IGNORECASE)
_ROW_END = re.compile(r"</tr\s*>", re.IGNORECASE)
_ROW_START = re.compile(r"<tr\b", re.IGNORECASE)
_THEAD_END = re.compile(r"</thead\s*>", re.IGNORECASE)
_ROWSPAN = re.compile(r"rowspan\s*=\s*[\"']?(\d+)", re.IGNORECASE)
_PIPE_TABLE = re.compile(
    r"^[ \t]*\|.*\|[ \t]*\n"  # header
    r"[ \t]*\|[ \t:|-]*-[ \t:|-]*\|[ \t]*$"  # separator
    # Rows, up to a line that is itself the header of a next table. Only dashes
    # in threes count there: a data row may hold "-" for "none".
    r"(?:\n(?!.*\n[ \t]*\|(?:[ \t]*:?-{3,}:?[ \t]*\|)+[ \t]*$)[ \t]*\|.*\|[ \t]*$)*",
    re.MULTILINE,
)
_PIPE_LINE = re.compile(r"[^\n]*\n|[^\n]+")
_PIPE_HEADER_LINES = 2
# A first row spanning more rows than this labels data; it is no header.
_MAX_SPANNED_HEADER_ROWS = 3
_TABLE_OPEN = "<table>"
_TABLE_CLOSE = "</table>"


class Segment(BaseModel):
    """A stretch of Markdown that is either one table or the text around tables."""

    text: str = Field(description="Original text, unchanged.")
    is_table: bool = Field(description="True if the text is exactly one table.")


def segment_tables(text: str) -> list[Segment]:
    """Separate tables from the text around them.

    Args:
        text: Markdown text.

    Returns:
        Segments in order; their texts join back to the input. Unclosed and
        nested HTML tables are part of the surrounding text.
    """
    segments: list[Segment] = []

    def add(part: str, is_table: bool) -> None:
        if part:
            segments.append(Segment(text=part, is_table=is_table))

    def add_text(part: str) -> None:
        position = 0
        for match in _PIPE_TABLE.finditer(part):
            add(part[position:match.start()], False)
            add(match.group(), True)
            position = match.end()
        add(part[position:], False)

    position = 0
    for start, end in _html_table_spans(text):
        add_text(text[position:start])
        add(text[start:end], True)
        position = end
    add_text(text[position:])
    return segments


def split_table(
    table: str, chunk_size: int, length: Callable[[str], int], repeat_header: bool,
    lead: str = "",
) -> list[str]:
    """Cut a table between rows, keeping ``rowspan`` groups together where they fit.

    Args:
        table: One table as returned by :func:`segment_tables`.
        chunk_size: Maximum part size in units of ``length``.
        length: Measures a text, e.g. in tokens.
        repeat_header: Start every part with the header row and complete the
            HTML table tags. False cuts only, so the parts join to the input.
        lead: Text the caller will put before the first part, e.g. a caption.
            The first part leaves room for it if its first rows still fit.

    Returns:
        Parts in order. A part exceeds ``chunk_size`` only if it is a single row.
    """
    is_html = _TABLE_TAG.match(table) is not None
    rows = _html_rows(table) if is_html else _PIPE_LINE.findall(table)
    header_count = _html_header_count(rows) if is_html else _PIPE_HEADER_LINES
    header = "".join(rows[:header_count])
    if is_html:
        first_row = _ROW_START.search(header)
        header = header[first_row.start():] if first_row else ""
    labels_data = header_count > _MAX_SPANNED_HEADER_ROWS and not _THEAD_END.search(table)
    if labels_data or length(header) > chunk_size // 2:
        header = ""

    def forms(raw: str, is_first: bool) -> list[str]:
        """Ways to write a part, most complete first."""
        if not repeat_header:
            return [raw]
        repeated = "" if is_first else header
        if is_html:
            return [_with_tags(repeated + raw), _with_tags(raw), raw]
        return [repeated + raw, raw]

    def fits(raw: str, is_first: bool) -> bool:
        return length((lead if is_first else "") + forms(raw, is_first)[0]) <= chunk_size

    groups = _row_groups(rows, header_count)
    if not fits("".join(row for group in groups[:2] for row in group), is_first=True):
        lead = ""

    parts: list[str] = []
    current = ""

    def close_part() -> None:
        options = forms(current, is_first=not parts)
        parts.append(next((o for o in options if length(o) <= chunk_size), current))

    for group in groups:
        whole = "".join(group)
        for unit in [whole] if fits(whole, is_first=not parts and not current) else group:
            if current and not fits(current + unit, is_first=not parts):
                close_part()
                current = ""
            current += unit
    if current:
        close_part()
    return parts


def _html_table_spans(text: str) -> list[tuple[int, int]]:
    """Return (start, end) of every closed HTML table that contains no other table."""
    tags = list(_TABLE_TAG.finditer(text))
    spans: list[tuple[int, int]] = []
    index = 0
    while index < len(tags):
        depth = deepest = 0
        end_index = None
        for position in range(index, len(tags)):
            depth += -1 if tags[position].group().startswith("</") else 1
            deepest = max(deepest, depth)
            if depth <= 0:
                end_index = position
                break
        if end_index is None:  # unclosed: go on with the next tag
            index += 1
            continue
        if deepest == 1:
            spans.append((tags[index].start(), tags[end_index].end()))
        index = end_index + 1
    return spans


def _html_rows(table: str) -> list[str]:
    """Cut after every ``</tr>``; text after the last row stays with that row."""
    rows: list[str] = []
    position = 0
    for match in _ROW_END.finditer(table):
        rows.append(table[position:match.end()])
        position = match.end()
    if not rows:
        return [table]
    rows[-1] += table[position:]
    return rows


def _html_header_count(rows: list[str]) -> int:
    """Count the ``<thead>`` rows, or the first row with the rows it spans."""
    for index, row in enumerate(rows):
        # The closing tag precedes the first body row in the same unit.
        if index and _THEAD_END.search(row):
            return index
    return min(_rowspan(rows[0]), len(rows))


def _rowspan(row: str) -> int:
    """Return the largest ``rowspan`` in a row, at least 1."""
    return max((int(span) for span in _ROWSPAN.findall(row)), default=1) or 1


def _row_groups(rows: list[str], header_count: int) -> list[list[str]]:
    """Group the header rows, and body rows that a ``rowspan`` links."""
    groups = [rows[:header_count]]
    start = header_count
    while start < len(rows):
        end = index = start
        while index <= end and index < len(rows):
            end = max(end, index + _rowspan(rows[index]) - 1)
            index += 1
        groups.append(rows[start:index])
        start = index
    return groups


def _with_tags(rows: str) -> str:
    """Add the opening and closing table tag where they are missing."""
    opening = "" if _TABLE_TAG.match(rows) else _TABLE_OPEN
    closing = "" if rows.rstrip().lower().endswith(_TABLE_CLOSE) else _TABLE_CLOSE
    return opening + rows + closing
