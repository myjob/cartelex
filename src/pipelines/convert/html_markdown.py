"""Convert EUR-Lex HTML documents to Markdown with the standard library.

Older EUR-Lex texts are flat ``<p>`` sequences without heading tags, so
headings are recovered from the text; chunking and section classification rely
on them. Recovery stops at the closing formula ("Done at ..."): the signature
block has to stay one run of text for the ``signature_block`` pipeline.
"""

import re
from html.parser import HTMLParser

from pydantic import BaseModel, Field

HTML_PARSER_NAME = "html_markdown"
OMITTED_TABLE = "(Table not included in the HTML source)"

_CONTENT_ID = "texteonly"
_SKIPPED_TAGS = frozenset({"head", "style", "script", "noscript"})
_BLOCK_TAGS = frozenset(
    {"p", "div", "ul", "ol", "li", "blockquote", "pre", "section", "article", "body", "table", "tr", "hr"}
    | {f"h{n}" for n in range(1, 7)}
)
_HEADING_TAGS = frozenset(f"h{n}" for n in range(1, 7))
_CELL_TAGS = frozenset({"td", "th"})

_CHARSET_RE = re.compile(rb"charset\s*=\s*[\"']?\s*([A-Za-z0-9_\-]+)", re.IGNORECASE)
_CHARSET_PROBE_BYTES = 4096
_FALLBACK_ENCODING = "cp1252"

_OMITTED_TABLE_RE = re.compile(r">\s*TABLE\s*>|>\s*TABLE POSITION\s*>", re.IGNORECASE)
_CLOSING_RE = re.compile(r"^Done at\b", re.IGNORECASE)
_FIXED_HEADING_RE = re.compile(
    r"^(?:Article \d+[a-z]?|Whereas\s*:|HAS(?: HEREBY)? (?:ADOPTED THIS DECISION|DECIDED AS FOLLOWS)\s*:?)$"
)
_LIST_OR_NOTE_RE = re.compile(r"^(?:[-–—•*]|\(|\d+[).]?\s|\W*$)")
_MAX_HEADING_CHARS = 120
_SENTENCE_END = (".", ",", ";", ":")


class HtmlMarkdown(BaseModel):
    """Markdown of one HTML document with its content metrics."""

    text: str = Field(description="Markdown text, ending with a newline.")
    table_count: int = Field(description="Tables converted.")
    omitted_tables: int = Field(description="Table placeholders whose content the source lacks.")


def decode_html(data: bytes) -> str:
    """Decode an HTML file: UTF-8 first, then the declared charset, then cp1252.

    UTF-8 comes first because EUR-Lex declares it under the obsolete name
    ``UNICODE-1-1-UTF-8``, and wrongly decoded UTF-8 practically never succeeds.

    Args:
        data: Raw file content.

    Returns:
        The decoded text; undecodable bytes are replaced as a last resort.
    """
    declared = _CHARSET_RE.search(data[:_CHARSET_PROBE_BYTES])
    for encoding in ("utf-8-sig", declared.group(1).decode("ascii") if declared else None):
        if encoding is None:
            continue
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode(_FALLBACK_ENCODING, errors="replace")


class _BlockParser(HTMLParser):
    """Collects text blocks, headings and tables in document order."""

    def __init__(self, content_only: bool) -> None:
        """Start empty.

        Args:
            content_only: Keep only the ``TexteOnly`` container, which leaves
                out the site banner and the bibliographic header.
        """
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.table_count = 0
        self._active = not content_only
        self._content_only = content_only
        self._div_depth = 0
        self._skip = 0
        self._text: list[str] = []
        self._heading = False
        self._tables = 0
        self._rows: list[list[str]] = []
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open a block, cell or skipped element."""
        if tag in _SKIPPED_TAGS:
            self._skip += 1
        if self._content_only and tag == "div":
            if self._active:
                self._div_depth += 1
            elif (dict(attrs).get("id") or "").casefold() == _CONTENT_ID:
                self._active, self._div_depth = True, 1
        if tag == "br":
            self._append("\n")
        elif self._tables and tag == "tr":
            self._end_cell()
            self._rows.append([])
        elif self._tables and tag in _CELL_TAGS:
            self._end_cell()
            self._cell = []
        elif tag in _BLOCK_TAGS:
            self._end_block()
            self._heading = tag in _HEADING_TAGS
            if tag == "table":
                self._tables += 1

    def handle_endtag(self, tag: str) -> None:
        """Close a block, cell or skipped element."""
        if tag in _SKIPPED_TAGS:
            self._skip = max(0, self._skip - 1)
        elif self._tables and tag in _CELL_TAGS:
            self._end_cell()
        elif tag == "table" and self._tables:
            self._end_cell()
            self._tables -= 1
            if not self._tables:
                self._end_table()
        elif tag in _BLOCK_TAGS:
            self._end_block()
        if self._content_only and tag == "div" and self._active:
            self._div_depth -= 1
            self._active = self._div_depth > 0

    def handle_data(self, data: str) -> None:
        """Collect text; source line breaks are plain spaces."""
        self._append(re.sub(r"\s+", " ", data))

    def close(self) -> None:
        """Flush what an unterminated document leaves open."""
        super().close()
        self._end_cell()
        self._end_table()
        self._end_block()

    def _append(self, text: str) -> None:
        """Add text to the open cell or block."""
        if self._active and not self._skip:
            (self._text if self._cell is None else self._cell).append(text)

    def _end_cell(self) -> None:
        """Store the open cell in the current row."""
        if self._cell is None:
            return
        if not self._rows:
            self._rows.append([])
        self._rows[-1].append(" ".join("".join(self._cell).split()).replace("|", "\\|"))
        self._cell = None

    def _end_block(self) -> None:
        """Store the open text block; inside a table a block is only a space."""
        if self._cell is not None:
            self._cell.append(" ")
            return
        lines = [" ".join(line.split()) for line in "".join(self._text).split("\n")]
        text = "\n".join(line for line in lines if line)
        if text:
            self.blocks.append(("heading" if self._heading else "text", text))
        self._text, self._heading = [], False

    def _end_table(self) -> None:
        """Render the collected rows as a pipe table."""
        rows = [row for row in self._rows if any(row)]
        self._rows = []
        if not rows:
            return
        width = max(len(row) for row in rows)
        lines = ["| " + " | ".join(row + [""] * (width - len(row))) + " |" for row in rows]
        lines.insert(1, "|" + " --- |" * width)
        self.blocks.append(("table", "\n".join(lines)))
        self.table_count += 1


def _is_heading(text: str) -> bool:
    """Tell whether an untagged paragraph reads like a heading."""
    if _FIXED_HEADING_RE.match(text):
        return True
    return (
        len(text) <= _MAX_HEADING_CHARS
        and "\n" not in text
        and text[0].isupper()
        and not text.endswith(_SENTENCE_END)
        and not _LIST_OR_NOTE_RE.match(text)
    )


def html_to_markdown(data: bytes) -> HtmlMarkdown:
    """Convert an HTML document to Markdown.

    Args:
        data: Raw HTML file content.

    Returns:
        The Markdown with its table counts.

    Raises:
        ValueError: If the document contains no text.
    """
    source = decode_html(data)
    omitted = 0
    content_only = re.search(r"id\s*=\s*[\"']?TexteOnly\b", source, re.IGNORECASE) is not None
    parser = _BlockParser(content_only)
    parser.feed(source)
    parser.close()

    out: list[str] = []
    closed = False
    for kind, text in parser.blocks:
        # EUR-Lex texts carry '>TABLE>' where the printed table was dropped.
        text, dropped = _OMITTED_TABLE_RE.subn(OMITTED_TABLE, text)
        omitted += dropped
        closed = closed or _CLOSING_RE.match(text) is not None
        promote = kind == "heading" or (kind == "text" and not closed and _is_heading(text))
        out.append("# " + " ".join(text.split()) if promote else text)
    if not out:
        raise ValueError("the HTML document contains no text")
    return HtmlMarkdown(
        text="\n\n".join(out) + "\n", table_count=parser.table_count, omitted_tables=omitted
    )
