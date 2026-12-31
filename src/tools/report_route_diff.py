"""Show where decision, book and case sheet differ on the report route.

Three sources say how a matter reached the Commission: the extracted facts, the
``Report route:`` line of the landmark cases in the book, and the hand-coded case
sheet. Each can err or follow another definition, so none is the truth here: the
workbook puts the differences first, with the evidence of every source. It only
reads from the database and needs no LLM.

Usage (from the repo root):
    .venv/bin/python -m tools.report_route_diff [--out reports/route_diff.xlsx]

Design: ``docs/claude/plans/2026-12-30-report-route-diff-design.md``.
"""

import argparse
import json
import logging
import re
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

import xlsxwriter
from pydantic import BaseModel, Field
from sqlalchemy import Engine, bindparam, text

from config.settings import settings
from pipelines.legal.report_route import filled_rows
from pipelines.rag.pgvector.session import make_engine
from reporting.report_niki_celex_facts import read_human_sheet
from tools.report_route_check import FACT_NAME, NOT_AVAILABLE, ROUTES, SEPARATOR, SHEET_COLUMN, parse_routes

logger = logging.getLogger(__name__)

EXCERPT_WIDTH = 500
MAX_CELL = 32_000
TITLE_COLUMN = "Parties_AG"
FLAG_COLUMN = "Leniency"
DATE_COLUMNS = ("inv_year", "inv_month", "inv_day")

_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december")
_ROUTE_LINE = re.compile(
    r"report\s+route\s*:?\s*(?P<sentence>.*?)\s*[-\u2022]?\s*"
    r"(?:date\s+of\s+the\s+decision|competition\s+commissioner|relevant\s+(?:product|geographic(?:al)?)\s+market"
    r"|description\s+of\s+the\s+case|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_DECISION_NUMBER = re.compile(r"\b(\d{4}|\d{2})/(\d{1,4})/(?:EEC|EC)\b")
_CASE_LINE = re.compile(r"\bCases?\s+(?:No\.?\s*)?(?:IV|COMP)/(?P<numbers>[^\n]{0,120})")
_CASE_NUMBER = re.compile(r"\b(\d{2})[.\s]?(\d{3})\b")
_BOOK_DATE = re.compile(rf"\b(\d{{1,2}})\s+({'|'.join(_MONTHS)})\s+(\d{{4}})\b", re.IGNORECASE)
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_OPENING = re.compile(r"\b(?:start|initiat|open)\w*\s+(?:a\s+|the\s+)?proceeding", re.IGNORECASE)
_ROUTE_WORDS: dict[str, re.Pattern[str]] = {
    "Notification": re.compile(
        r"\bnotifi(?:ed|cations?)\b|\bapplications?\s+for\s+(?:negative\s+clearance|exemption)", re.IGNORECASE),
    "Complaint": re.compile(r"\bcomplaints?\b", re.IGNORECASE),
    "Commission": re.compile(r"\bown\s+initiative\b|\bcommission\s+initiative\b", re.IGNORECASE),
    "Leniency": re.compile(r"\bleniency\b", re.IGNORECASE),
}

# Book entries whose own text cannot lead to the decision, by route sentence. Checked by hand.
_BOOK_CORRECTIONS: dict[str, str] = {
    # De Laval-Stork (I): the heading with decision 77/543/EEC is in the preceding chunk.
    "Notification for exemption submitted to the Commission on 2 March 1973 by Stork Roterende Werktuigen BV":
        "CELEX-31977D0543",
    # Continental Can: the book prints 72/71/EEC; case IV/26.811 is decision 72/21/EEC.
    "Commission decision of 9 April 1970 to start proceedings on its own initiative": "CELEX-31972D0021",
}

_BOOK_SQL = text(
    "SELECT path, document FROM celex_facts.pg_embedding_book_qwen "
    r"WHERE document ~* 'report\s+route' ORDER BY doc_pos"
)
_CASE_SQL = text("SELECT celex_id, case_id FROM celex_facts.celex_case_id WHERE case_id IS NOT NULL")
_CORPUS_SQL = text("SELECT DISTINCT celex_id FROM celex_facts.facts")
_FACT_SQL = text(
    "SELECT DISTINCT ON (celex_id, name) celex_id, name, value_md, value_json, references_doc_json "
    "FROM celex_facts.facts WHERE name IN :names ORDER BY celex_id, name, created_at DESC"
).bindparams(bindparam("names", expanding=True))
_PASSAGE_SQL = text(
    "SELECT celex_id, doc_pos, document FROM celex_facts.pg_embedding_qwen "
    "WHERE celex_id IN :ids AND doc_pos IN :positions"
).bindparams(bindparam("ids", expanding=True), bindparam("positions", expanding=True))


class Status(StrEnum):
    """Outcome of a comparison; the value is the sheet name."""

    DIFFERENCE = "Differences"
    NOT_FOUND = "Route not found"
    AGREEMENT = "Agreements"


class BookEntry(BaseModel):
    """The route line of one landmark case in the book."""

    path: str = Field(description="Section path in the book")
    sentence: str = Field(description="Text after 'Report route:'")
    routes: frozenset[str] = Field(description="Routes the sentence names; empty if none of the four")
    dates: frozenset[date] = Field(description="Dates in the sentence")
    decision_celex: str | None = Field(description="CELEX id built from the decision number, if one is stated")
    case_numbers: tuple[str, ...] = Field(description="Five-digit case numbers of the entry")


class SourceView(BaseModel):
    """What one source says about one decision."""

    routes: frozenset[str] = Field(description="Routes named; empty if the source names none")
    evidence: str = Field(default="", description="Evidence the source gives")
    dates: frozenset[date] = Field(default=frozenset(), description="Dates belonging to the route")
    leniency_flag: bool | None = Field(default=None, description="The sheet's Leniency column, if filled")


class DiffRow(BaseModel):
    """One compared decision."""

    decision_id: str = Field(description="Decision key")
    title: str = Field(description="Short case name")
    status: Status = Field(description="Outcome")
    positions: str = Field(description="Sources grouped by the routes they name")
    sources: dict[str, SourceView | None] = Field(description="View per source; None without an entry")
    hints: list[str] = Field(description="Neutral remarks on the difference")


def _squash(value: str) -> str:
    """Collapse whitespace."""
    return re.sub(r"\s+", " ", value).strip()


def _make_date(year: str, month: int, day: str) -> date | None:
    """Return a date, or ``None`` if the parts are no calendar date."""
    try:
        return date(int(year), month, int(day))
    except ValueError:
        return None


def find_dates(value: str) -> frozenset[date]:
    """Find dates written as ``15 January 1986`` or ``1986-01-15``.

    Args:
        value: Any text.

    Returns:
        The valid calendar dates.
    """
    found = [_make_date(y, _MONTHS.index(m.lower()) + 1, d) for d, m, y in _BOOK_DATE.findall(value)]
    found += [_make_date(y, int(m), d) for y, m, d in _ISO_DATE.findall(value)]
    return frozenset(day for day in found if day)


def _decision_celex(value: str) -> str | None:
    """Build the CELEX id of the last decision number in a text."""
    numbers = _DECISION_NUMBER.findall(value)
    if not numbers:
        return None
    year, number = numbers[-1]
    return f"CELEX-3{year if len(year) == 4 else '19' + year}D{int(number):04d}"


def parse_book_entry(path: str, document: str) -> BookEntry | None:
    """Read the route line of a book chunk.

    The section path identifies the decision only if the text before the route
    names neither a decision nor a case: a chunk can sit under the heading of the
    preceding case.

    Args:
        path: Section path of the chunk.
        document: Text of the chunk.

    Returns:
        The entry, or ``None`` if the chunk has no route line.
    """
    match = _ROUTE_LINE.search(document)
    if not match:
        return None
    before = document[: match.start()]
    sentence = _squash(match["sentence"])
    case_lines = list(_CASE_LINE.finditer(before))
    cases = tuple("".join(parts) for parts in _CASE_NUMBER.findall(case_lines[-1]["numbers"])) if case_lines else ()
    celex = _decision_celex(before)
    if celex is None and not case_lines:
        celex = _decision_celex(path)
    return BookEntry(
        path=path,
        sentence=sentence,
        routes=frozenset(route for route, words in _ROUTE_WORDS.items() if words.search(sentence)),
        dates=find_dates(sentence),
        decision_celex=celex,
        case_numbers=cases,
    )


def group_by_case(cases: Iterable[tuple[str, str]]) -> dict[str, set[str]]:
    """Group decisions by five-digit case number.

    A suffix (``IV/37792-1``) counts the decisions of a case and is not part of its number.

    Args:
        cases: Pairs of decision id and stored case id.

    Returns:
        Decision ids per case number; shorter case numbers are left out, as the book entries have none.
    """
    by_case: dict[str, set[str]] = defaultdict(set)
    for decision_id, case_id in cases:
        for parts in _CASE_NUMBER.findall(case_id):
            by_case["".join(parts)].add(decision_id)
    return by_case


def match_book_entry(entry: BookEntry, known: Collection[str], by_case: Mapping[str, Collection[str]]) -> str | None:
    """Find the decision a book entry is about.

    A hand-checked correction (``_BOOK_CORRECTIONS``) goes before the numbers in the text.

    Args:
        entry: The book entry.
        known: Ids of all decisions of the corpus and the sheet.
        by_case: Decision ids per five-digit case number.

    Returns:
        The decision id, or ``None`` if there is none or more than one.
    """
    corrected = _BOOK_CORRECTIONS.get(entry.sentence)
    if corrected in known:
        return corrected
    if entry.decision_celex in known:
        return entry.decision_celex
    found = {decision_id for number in entry.case_numbers for decision_id in by_case.get(number, ())}
    if entry.decision_celex:
        # One case can have several decisions; a CELEX id with another number is a different one.
        found = {decision_id for decision_id in found if not decision_id.startswith("CELEX-")}
    return found.pop() if len(found) == 1 else None


def _label(routes: Collection[str]) -> str:
    """Join routes in the order of the sheet's vocabulary."""
    ordered = [route for route in ROUTES if route in routes]
    return SEPARATOR.join([*ordered, *sorted(set(routes) - set(ROUTES))]) or NOT_AVAILABLE


def _hints(sources: Mapping[str, SourceView]) -> list[str]:
    """Describe a comparison without judging it."""
    hints: list[str] = []
    naming = {name: view for name, view in sources.items() if view.routes}
    if len({view.routes for view in naming.values()}) > 1:
        for route in ROUTES:
            holders = [name for name, view in naming.items() if route in view.routes]
            if len(holders) == 1:
                hints.append(f"{route} named only by {holders[0]}")
    sheet, book = sources.get("sheet"), sources.get("book")
    if sheet and "Leniency" in sheet.routes and sheet.leniency_flag is False:
        hints.append("sheet names Leniency but its Leniency flag is 0")
    if book and "Commission" in book.routes and _OPENING.search(book.evidence):
        hints.append("book cites the opening of proceedings, which can follow another origin")
    if book and not book.routes:
        hints.append("book sentence fits none of the four routes")
    holders_by_day: dict[date, list[str]] = defaultdict(list)
    for name, view in sources.items():
        for day in view.dates:
            holders_by_day[day].append(name)
    hints += [f"{day} in {' + '.join(names)}" for day, names in sorted(holders_by_day.items()) if len(names) > 1]
    return hints


def compare(
    decision_id: str, title: str, *, decision: SourceView | None, book: SourceView | None, sheet: SourceView | None
) -> DiffRow | None:
    """Compare what the sources say about one decision.

    Args:
        decision_id: Decision key.
        title: Short case name.
        decision: View of the extracted facts, ``None`` if not extracted.
        book: View of the book, ``None`` without an entry.
        sheet: View of the case sheet, ``None`` without a label.

    Returns:
        The row, or ``None`` if fewer than two sources have an entry or none names a route.
    """
    sources = {"decision": decision, "book": book, "sheet": sheet}
    present = {name: view for name, view in sources.items() if view is not None}
    groups: dict[str, list[str]] = defaultdict(list)
    for name, view in present.items():
        groups[_label(view.routes)].append(name)
    named = set(groups) - {NOT_AVAILABLE}
    if len(present) < 2 or not named:
        return None
    if len(named) > 1:
        status = Status.DIFFERENCE
    else:
        status = Status.NOT_FOUND if NOT_AVAILABLE in groups else Status.AGREEMENT
    return DiffRow(
        decision_id=decision_id,
        title=title,
        status=status,
        positions=" | ".join(f"{' + '.join(names)}: {label}" for label, names in groups.items()),
        sources=sources,
        hints=_hints(present),
    )


def excerpt(passage: str, terms: Iterable[str], width: int = EXCERPT_WIDTH) -> str:
    """Cut a passage around the first term it contains.

    Args:
        passage: Full text.
        terms: Terms in order of preference, compared ignoring case.
        width: Approximate length of the excerpt.

    Returns:
        The excerpt; the start of the passage if no term occurs.
    """
    clean = _squash(passage)
    lowered = clean.lower()
    hit = next((at for term in terms if term and (at := lowered.find(_squash(term).lower())) >= 0), 0)
    start = max(0, hit - width // 3)
    end = start + width
    return f"{'... ' if start else ''}{clean[start:end]}{' ...' if end < len(clean) else ''}"


def _search_terms(rows: Sequence[dict[str, Any]]) -> list[str]:
    """Return what to look for in a cited passage: dates as written, then names and the basis."""
    values = [str(value) for row in rows for value in row.values() if value]
    days = sorted(day for value in values for day in find_dates(value))
    written = [f"{day.day} {_MONTHS[day.month - 1]} {day.year}" for day in days]
    return written + [value[:60] for value in values if not _ISO_DATE.fullmatch(value) and len(value) > 3]


def decision_view(
    decision_id: str, facts: Mapping[str, Mapping[str, Any]], passages: Mapping[tuple[str, int], str]
) -> SourceView | None:
    """Collect the extracted routes of a decision with their evidence.

    Args:
        decision_id: Decision key.
        facts: Latest ``report_route*`` facts of the decision by name.
        passages: Passage texts by decision and position.

    Returns:
        The view, or ``None`` if the combined fact is not stored yet.
    """
    if FACT_NAME not in facts:
        return None
    lines: list[str] = []
    dates: set[date] = set()
    for route in ROUTES:
        fact = facts.get(f"{FACT_NAME}_{route.lower()}")
        rows = filled_rows(fact["value_json"] or []) if fact else []
        if not rows:
            continue
        for row in rows:
            lines.append(f"[{route}] " + ", ".join(f"{key}: {value}" for key, value in row.items() if value))
            dates |= find_dates(str(row.get("date") or ""))
        for position in dict.fromkeys(fact["references_doc_json"] or []):
            if passage := passages.get((decision_id, position)):
                lines.append(f'  passage {position}: "{excerpt(passage, _search_terms(rows))}"')
    return SourceView(
        routes=parse_routes(facts[FACT_NAME]["value_md"]), evidence="\n".join(lines), dates=frozenset(dates)
    )


def sheet_view(row: Mapping[str, Any]) -> SourceView | None:
    """Read the sheet's label and the columns that bear on it.

    Args:
        row: One row of the case sheet.

    Returns:
        The view, or ``None`` without a label.
    """
    routes = parse_routes(row[SHEET_COLUMN])
    if not routes:
        return None
    cells = [str(row[name]).strip().removesuffix(".0") for name in DATE_COLUMNS if row[name] is not None]
    numeric = len(cells) == len(DATE_COLUMNS) and all(cell.isdecimal() for cell in cells)
    day = _make_date(cells[0], int(cells[1]), cells[2]) if numeric else None
    flag = {"0": False, "1": True}.get(str(row[FLAG_COLUMN]).strip().removesuffix(".0"))
    shown = day.isoformat() if day else " / ".join(dict.fromkeys(cells)) or "not given"
    return SourceView(
        routes=routes,
        evidence=f"label only, no reason given\ninvestigation date: {shown}\nLeniency flag: {row[FLAG_COLUMN]}",
        dates=frozenset({day} if day else ()),
        leniency_flag=flag,
    )


def _fetch_facts(engine: Engine) -> dict[str, dict[str, dict[str, Any]]]:
    """Return the latest route facts per decision and name."""
    names = [FACT_NAME, *(f"{FACT_NAME}_{route.lower()}" for route in ROUTES)]
    facts: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    with engine.connect() as conn:
        for row in conn.execute(_FACT_SQL, {"names": names}).mappings():
            stored = row["value_json"]
            rows = json.loads(stored) if isinstance(stored, str) else stored
            facts[row["celex_id"]][row["name"]] = {**row, "value_json": rows}
    return facts


def _fetch_passages(engine: Engine, facts: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> dict[tuple[str, int], str]:
    """Return the passages the facts cite."""
    wanted = {
        (decision_id, position)
        for named in facts.values()
        for fact in named.values()
        for decision_id in (fact["celex_id"],)
        for position in fact["references_doc_json"] or []
    }
    if not wanted:
        return {}
    params = {"ids": sorted({key[0] for key in wanted}), "positions": sorted({key[1] for key in wanted})}
    with engine.connect() as conn:
        rows = conn.execute(_PASSAGE_SQL, params).all()
    return {(decision_id, position): body for decision_id, position, body in rows if (decision_id, position) in wanted}


def build_rows(engine: Engine, human_xlsx: Path) -> tuple[list[DiffRow], list[BookEntry]]:
    """Load the three sources and compare them.

    Args:
        engine: Engine on the celex_facts database.
        human_xlsx: The human case sheet.

    Returns:
        The compared decisions, and the book entries that match no single decision.

    Raises:
        ValueError: If the sheet lacks a required column.
        sqlalchemy.exc.SQLAlchemyError: On database failures.
    """
    sheet = {row["decision_id"]: row for row in read_human_sheet(human_xlsx).iter_rows(named=True)}
    with engine.connect() as conn:
        chunks = conn.execute(_BOOK_SQL).all()
        cases = conn.execute(_CASE_SQL).all()
        corpus = set(conn.execute(_CORPUS_SQL).scalars())
    by_case = group_by_case(cases)
    known = corpus | set(sheet)
    books: dict[str, BookEntry] = {}
    unmatched: list[BookEntry] = []
    for path, document in chunks:
        entry = parse_book_entry(path, document)
        if entry is None:
            continue
        decision_id = match_book_entry(entry, known, by_case)
        if decision_id is None or decision_id in books:
            unmatched.append(entry)
        else:
            books[decision_id] = entry
    facts = _fetch_facts(engine)
    passages = _fetch_passages(engine, facts)
    rows = []
    for decision_id in sorted(set(facts) | set(books) | set(sheet)):
        entry, labels = books.get(decision_id), sheet.get(decision_id)
        rows.append(compare(
            decision_id,
            str((labels or {}).get(TITLE_COLUMN) or ""),
            decision=decision_view(decision_id, facts.get(decision_id, {}), passages),
            book=SourceView(routes=entry.routes, evidence=f'"{entry.sentence}"\n{entry.path}', dates=entry.dates)
            if entry else None,
            sheet=sheet_view(labels) if labels else None,
        ))
    return [row for row in rows if row], unmatched


def write_workbook(path: Path, rows: Sequence[DiffRow], unmatched: Sequence[BookEntry]) -> None:
    """Write the comparison, differences first.

    Route cells that name the same routes share a colour within a row; the
    colours carry no judgement.

    Args:
        path: Target workbook; its folder must exist.
        rows: Compared decisions.
        unmatched: Book entries without a decision.

    Raises:
        xlsxwriter.exceptions.FileCreateError: If the file cannot be written.
    """
    headers = ("decision_id", "title", "decision route", "book route", "sheet route", "who says what", "hints",
               "decision evidence", "book evidence", "sheet evidence", "reviewer note")
    widths = (22, 28, 18, 18, 18, 34, 36, 80, 50, 28, 30)
    options = {"strings_to_formulas": False, "strings_to_urls": False}
    with xlsxwriter.Workbook(str(path), options) as workbook:
        plain = workbook.add_format({"text_wrap": True, "valign": "top"})
        bold = workbook.add_format({"bold": True, "text_wrap": True, "valign": "top", "bottom": 1})
        colours = [workbook.add_format({"text_wrap": True, "valign": "top", "bg_color": colour})
                   for colour in ("#CFE2F3", "#FCE5CD", "#E6D9F2")]

        def add_sheet(name: str, head: Sequence[str], sizes: Sequence[int], count: int) -> Any:
            sheet = workbook.add_worksheet(name)
            for column, (label, size) in enumerate(zip(head, sizes, strict=True)):
                sheet.set_column(column, column, size)
                sheet.write_string(0, column, label, bold)
            sheet.freeze_panes(1, 1)
            sheet.autofilter(0, 0, count, len(head) - 1)
            return sheet

        for status in Status:
            chosen = [row for row in rows if row.status is status]
            sheet = add_sheet(status.value, headers, widths, len(chosen))
            for line, row in enumerate(chosen, start=1):
                views = list(row.sources.values())
                labels = [_label(view.routes) if view else "no entry" for view in views]
                named = list(dict.fromkeys(label for label, view in zip(labels, views, strict=True)
                                           if view and view.routes))
                cells = [row.decision_id, row.title, *labels, row.positions, "\n".join(row.hints),
                         *(view.evidence if view else "" for view in views), ""]
                for column, value in enumerate(cells):
                    is_route = 2 <= column <= 4 and value in named
                    style = colours[named.index(value)] if is_route and status is Status.DIFFERENCE else plain
                    sheet.write_string(line, column, value[:MAX_CELL], style)
        sheet = add_sheet("Book not matched", ("decision number", "case numbers", "route", "sentence", "section"),
                          (22, 22, 18, 80, 80), len(unmatched))
        for line, entry in enumerate(unmatched, start=1):
            cells = [entry.decision_celex or "", ", ".join(entry.case_numbers), _label(entry.routes), entry.sentence,
                     entry.path]
            for column, value in enumerate(cells):
                sheet.write_string(line, column, value[:MAX_CELL], plain)


def main(argv: list[str] | None = None) -> None:
    """Compare the sources and write the workbook.

    Args:
        argv: Command-line arguments; ``None`` reads ``sys.argv``.

    Raises:
        OSError: If the case sheet cannot be read.
        sqlalchemy.exc.SQLAlchemyError: On database failures.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=Path(f"reports/report_route_diff_{datetime.now():%Y%m%d%H%M%S}.xlsx"),
                        help="Workbook to write (default reports/report_route_diff_<timestamp>.xlsx)")
    parser.add_argument("--human-xlsx", type=Path, default=Path(settings.REPORT_NIKI_HUMAN_XLSX_PATH),
                        help="Human case sheet (default settings.REPORT_NIKI_HUMAN_XLSX_PATH)")
    args = parser.parse_args(argv)
    rows, unmatched = build_rows(make_engine(), args.human_xlsx)
    write_workbook(args.out, rows, unmatched)
    counts = Counter(row.status for row in rows)
    logger.info("%s; book entries not matched: %d", ", ".join(f"{status.value}: {counts[status]}" for status in Status),
                len(unmatched))
    logger.info("wrote %s", args.out)


if __name__ == "__main__":
    main()
