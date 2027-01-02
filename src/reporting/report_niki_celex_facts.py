"""Eddy report with analysis-ready fact columns and the human case sheet.

Extends a finished workbook of :mod:`reporting.report_eddy_celex_facts` with:

- clean columns derived from the JSON facts (names, numbers, fine totals);
- columns of Niki's case sheet, joined on ``decision_id`` = ``celex``;
- the sheet ``column_dictionary`` describing every column.

Rows, diagnostics and raw facts are taken from the eddy workbook as they are, so
both files describe the same state and no database is needed. The clean columns
need the JSON values, which only the facts report holds; it must be the one the
eddy report was built from.

Design: ``docs/claude/plans/2026-12-28-niki-report-design.md``.

Usage (from the repo root):
    .venv/bin/python -m reporting.report_niki_celex_facts \\
        [--eddy-report PATH --facts-report PATH] [--human-xlsx PATH] [--output-dir DIR]

Without --eddy-report the facts report (unless given) and the eddy report are
created first.
"""

import argparse
import json
import logging
import re
import sys
from collections import Counter
from pathlib import Path

import polars as pl
from pydantic import BaseModel, Field, field_validator

from config.settings import settings
from pipelines.rag.pgvector.session import make_engine
from reporting import report_eddy_celex_facts as eddy
from reporting.niki_column_dictionary import (
    CLEAN_DOCS,
    CONDUCT_FLAG_COLUMNS,
    HUMAN_ALIASES,
    build_column_dictionary,
)
from reporting.utils.fine_amounts import summarise_fines

log = logging.getLogger(__name__)

OUTPUT_PREFIX = "niki_celex_fact_report"
JSON_SHEET = "Facts (json)"
FACT_NAMES_SHEET = "fact_names"
SHEET_DICTIONARY = "column_dictionary"
HUMAN_KEY = "celex"
HUMAN_SUFFIX = "_sheet"
SEPARATOR = "; "

HUMAN_COLUMNS: tuple[str, ...] = (
    "Party_Names_AG", "party_names_EC", "Number_of_Parties_AG", "number_parties_EC", "nace_code",
    "nace", "Points", "Parties_AG", "title_EC", "Treaty", "Article", "legal_basis_EC",
    "Nature of Conduct", *CONDUCT_FLAG_COLUMNS,
    "Sub_Classification_AG", "OECD_Sector_AG", "ManufacturingSub_AG",
    "inv_year", "inv_month", "inv_day", "dec_year", "dec_month", "dec_day", "Minimum Fine",
    "Maximum Fine", "Fines", "Responsible Commissioner", "Responsible Director General",
    "Leniency", "Indicator_Decision", "Formal Decision", "Indicator_Remedies_AG", "Remedies_AG",
    "Report Route",
)
# Codes whose zeros carry meaning ("01.10").
_TEXT_COLUMNS = frozenset({"nace_code", "nace"})
# Counters of the eddy sheets; every other eddy column is text.
_EDDY_INT_COLUMNS = frozenset({
    "loader_row", "rows_sharing_decision", "n_source_docs", "n_chunks", "n_facts_db",
    "n_fact_errors", "rows"})
_COMPANY_KEYS = ("company", "companies")
_ARTICLE_NUMBER = re.compile(r"\d+")
# The sheet's marker for "not known".
_PLACEHOLDER = "\u2026"
# Excel's binary tail of a decimal typed by hand: 4.0999999999999996 for 4.1.
_FLOAT_TAIL = re.compile(r"-?\d+\.\d{14,}")
# Plain digits: polars' default would show the year 1988 as 1,988.
_FORMATS: dict[type[pl.DataType], str] = {pl.Int64: "0", pl.Float64: "General"}

_CLEAN_SCHEMA: dict[str, type[pl.DataType]] = {
    "decision_id": pl.String, "companies_investigated_clean": pl.String,
    "number_undertaking_clean": pl.Int64, "recitals_max_clean": pl.Int64,
    "recitals_found_clean": pl.Int64, "recitals_status": pl.String,
    "law_article_operative_clean": pl.String, "company_recidivism_clean": pl.String,
    "min_fine": pl.Float64, "max_fine": pl.Float64, "sum_fines_all_rows": pl.Float64,
    "sum_fines_distinct": pl.Float64, "fines_sums_differ": pl.Boolean,
    "fines_currency": pl.String, "fines_note": pl.String,
}


class NikiReportInputs(BaseModel):
    """Validated input and output locations of one report run."""

    eddy_report_path: Path = Field(description="Finished eddy report workbook.")
    facts_report_path: Path = Field(description="Facts report workbook the eddy report was built from.")
    human_path: Path = Field(description="Human case sheet workbook.")
    output_dir: Path = Field(description="Directory the report workbook is written to.")

    @field_validator("eddy_report_path", "facts_report_path", "human_path")
    @classmethod
    def _must_exist(cls, value: Path) -> Path:
        """Reject an input file that does not exist.

        Args:
            value: Input path.

        Returns:
            The path unchanged.

        Raises:
            ValueError: If the file does not exist.
        """
        if not value.is_file():
            raise ValueError(f"file not found: {value}")
        return value


def read_eddy_report(path: Path) -> dict[str, pl.DataFrame]:
    """Read the sheets of an eddy report workbook.

    Args:
        path: Eddy report workbook.

    Returns:
        Frame per sheet name, counters as integers and all else as text. The
        eddy report leaves out empty sheets, so only the main one is certain.

    Raises:
        ValueError: If the main sheet or one of its diagnostic columns is missing.
    """
    sheets = pl.read_excel(path, sheet_id=0, engine="openpyxl", infer_schema_length=0)
    main = sheets.get(eddy.SHEET_MANIFEST)
    if main is None:
        raise ValueError(f"{path.name} has no sheet {eddy.SHEET_MANIFEST}")
    if missing := [c for c in eddy.DIAGNOSTIC_COLUMNS if c not in main.columns]:
        raise ValueError(f"{path.name} is not an eddy report, it lacks: {', '.join(missing)}")
    return {name: frame.with_columns(pl.col(c).cast(pl.Int64) for c in frame.columns if c in _EDDY_INT_COLUMNS)
            for name, frame in sheets.items()}


def check_same_snapshot(extended: pl.DataFrame, facts: pl.DataFrame, n_base: int) -> None:
    """Make sure the eddy report was built from this facts report.

    Args:
        extended: Main sheet of the eddy report.
        facts: Markdown sheet of the facts report.
        n_base: Number of leading manifest and diagnostic columns.

    Raises:
        ValueError: If fact names, processed decisions or fact values differ.
    """
    raw = extended.columns[n_base:]
    base = set(extended.columns[:n_base])
    renamed = facts.rename({eddy.REPORT_ID_COLUMN: "decision_id"} | {
        c: f"{c}{eddy.FACT_COLUMN_SUFFIX}" for c in facts.columns
        if c != eddy.REPORT_ID_COLUMN and c in base})
    problem = None
    if set(raw) != set(renamed.columns) - {"decision_id"}:
        problem = "different fact names"
    else:
        expected = extended.select("decision_id").join(
            renamed.with_columns(known=pl.lit(True)), on="decision_id", how="left", maintain_order="left")
        processed = extended["report_status"] == eddy.STATUS_PROCESSED
        if (processed != expected["known"].fill_null(False)).any():
            problem = "different processed decisions"
        elif changed := [c for c in raw if extended[c].ne_missing(expected[c]).any()]:
            problem = f"different values in {', '.join(changed[:5])}"
    if problem:
        raise ValueError(f"eddy report and facts report are from different runs: {problem}")


def _fact_rows(decision_id: str, name: str, cell: str | None) -> list[dict]:
    """Decode one JSON fact cell.

    Args:
        decision_id: Decision, for the log.
        name: Fact name, for the log.
        cell: Cell text; None when the fact is not stored.

    Returns:
        The fact's rows; empty when missing or not a JSON list.
    """
    if not cell:
        return []
    try:
        value = json.loads(cell)
    except json.JSONDecodeError:
        value = None
    if not isinstance(value, list):
        log.warning("%s: fact %s is not a JSON list, left blank", decision_id, name)
        return []
    return [row for row in value if isinstance(row, dict)]


def _join_names(rows: list[dict]) -> str | None:
    """Join the company names of fact rows.

    Args:
        rows: Fact rows with a ``company`` or ``companies`` key.

    Returns:
        Distinct names in order, joined with ``'; '``; None without any.
    """
    names = (next((str(row[k]) for k in _COMPANY_KEYS if row.get(k)), "") for row in rows)
    clean = (" ".join(name.replace(";", ",").split()) for name in names)
    return SEPARATOR.join(dict.fromkeys(n for n in clean if n and n != "NA")) or None


def _clean_row(decision_id: str, cells: dict[str, str | None]) -> dict[str, object]:
    """Derive the clean columns of one decision.

    Args:
        decision_id: The decision.
        cells: JSON cell per fact name.

    Returns:
        Values keyed by the columns of :data:`_CLEAN_SCHEMA`.
    """
    def rows(name: str) -> list[dict]:
        """Return the rows of one fact."""
        return _fact_rows(decision_id, name, cells.get(name))

    recitals = next(iter(rows("recitals_max")), {})
    articles = [m[0] for row in rows("law_article_operative")
                if (m := _ARTICLE_NUMBER.search(str(row.get("law_article") or "")))]
    repeat = [r for r in rows("company_recidivism")
              if str(r.get("recidivism")).strip().casefold() == "true"]
    return {
        "decision_id": decision_id,
        "companies_investigated_clean": _join_names(rows("companies_investigated")),
        "number_undertaking_clean": next(iter(rows("number_undertaking")), {}).get("number_undertaking"),
        "recitals_max_clean": recitals.get("recitals_max"),
        "recitals_found_clean": recitals.get("recitals_found"),
        "recitals_status": recitals.get("status"),
        "law_article_operative_clean": SEPARATOR.join(dict.fromkeys(articles)) or None,
        "company_recidivism_clean": _join_names(repeat),
        **summarise_fines(rows("fines")).model_dump(),
    }


def build_clean_facts(facts_json: pl.DataFrame) -> pl.DataFrame:
    """Derive the clean columns of every decision.

    Args:
        facts_json: Sheet ``Facts (json)``, one JSON cell per fact.

    Returns:
        ``decision_id`` plus the clean columns.
    """
    return pl.DataFrame(
        [_clean_row(row.pop(eddy.REPORT_ID_COLUMN), row) for row in facts_json.iter_rows(named=True)],
        schema=_CLEAN_SCHEMA)


def _typed(column: pl.Series) -> pl.Series:
    """Turn an all-numeric text column into numbers.

    Args:
        column: Text column of the human sheet.

    Returns:
        Int64 or Float64 when every filled cell is numeric, else text with
        Excel's float tails rounded.
    """
    if column.name in _TEXT_COLUMNS or column.null_count() == len(column):
        return column
    numbers = column.cast(pl.Float64, strict=False)
    if numbers.null_count() > column.null_count():
        return column.map_elements(
            lambda v: str(round(float(v), 10)) if _FLOAT_TAIL.fullmatch(v) else v, return_dtype=pl.String)
    whole = numbers.drop_nulls()
    return numbers.cast(pl.Int64) if (whole == whole.round()).all() else numbers.round(10)


def read_human_sheet(path: Path) -> pl.DataFrame:
    """Read the requested columns of the human case sheet.

    Args:
        path: Workbook; its first sheet is read.

    Returns:
        ``decision_id`` plus :data:`HUMAN_COLUMNS`, one row per decision.

    Raises:
        ValueError: If a requested column is missing.
    """
    df = pl.read_excel(path, engine="openpyxl", infer_schema_length=0)
    if missing := [c for c in (HUMAN_KEY, *HUMAN_COLUMNS) if c not in df.columns]:
        raise ValueError(f"{path.name} lacks the columns: {', '.join(missing)}")
    df = df.select(pl.col(HUMAN_KEY).str.strip_chars().alias("decision_id"), *HUMAN_COLUMNS).filter(
        pl.col("decision_id").is_not_null()).with_columns(
        pl.when(pl.col(c).str.strip_chars() != _PLACEHOLDER).then(pl.col(c)).alias(c) for c in HUMAN_COLUMNS)
    if repeated := df.filter(pl.col("decision_id").is_duplicated())["decision_id"].unique().to_list():
        log.warning("human sheet repeats %s; first row used", ", ".join(sorted(repeated)))
    df = df.unique("decision_id", keep="first", maintain_order=True)
    return df.with_columns(_typed(df[c]) for c in HUMAN_COLUMNS)


def assemble_sheet(extended: pl.DataFrame, clean: pl.DataFrame, human: pl.DataFrame,
                   n_base: int) -> tuple[pl.DataFrame, dict[str, str]]:
    """Insert the clean and human columns before the raw facts.

    Args:
        extended: Frame from :func:`reporting.report_eddy_celex_facts.build_extended_manifest`.
        clean: Frame from :func:`build_clean_facts`.
        human: Frame from :func:`read_human_sheet`.
        n_base: Number of leading manifest and diagnostic columns.

    Returns:
        The sheet, and the reported to original name of each human column.

    Raises:
        ValueError: If two headers are equal ignoring case (Excel drops such a table).
    """
    clean_names, originals = clean.columns[1:], human.columns[1:]
    taken = {c.casefold() for c in (*extended.columns, *clean_names)}
    wanted = {c: HUMAN_ALIASES.get(c, c) for c in originals}
    names = {c: f"{name}{HUMAN_SUFFIX}" if name.casefold() in taken else name for c, name in wanted.items()}
    headers = [*extended.columns[:n_base], *clean_names, *names.values(), *extended.columns[n_base:]]
    counts = Counter(h.casefold() for h in headers)
    if clashes := [h for h in headers if counts[h.casefold()] > 1]:
        raise ValueError(f"headers equal ignoring case: {', '.join(clashes)}")
    sheet = extended.join(clean, on="decision_id", how="left", maintain_order="left").join(
        human.rename(names), on="decision_id", how="left", maintain_order="left")
    return sheet.select(headers), {new: old for old, new in names.items()}


def read_questions(path: Path) -> dict[str, str]:
    """Read the extraction question of each fact.

    Args:
        path: Facts report workbook.

    Returns:
        Question per fact name; facts without one are left out.
    """
    df = pl.read_excel(path, sheet_name=FACT_NAMES_SHEET, engine="openpyxl", infer_schema_length=0)
    return {name: question for name, question in df.select("name", "question").iter_rows() if question}


def build_report(inputs: NikiReportInputs) -> Path:
    """Build and write the workbook.

    Args:
        inputs: Validated input/output locations.

    Returns:
        Path of the written workbook.

    Raises:
        ValueError: If an input lacks columns or the two reports do not match.
    """
    sheets = read_eddy_report(inputs.eddy_report_path)
    extended = sheets.pop(eddy.SHEET_MANIFEST)
    # The diagnostic columns close the base block; the raw facts follow.
    n_base = extended.columns.index(eddy.DIAGNOSTIC_COLUMNS[-1]) + 1
    check_same_snapshot(extended, eddy.read_facts_report(inputs.facts_report_path), n_base)
    clean = build_clean_facts(eddy.read_facts_report(inputs.facts_report_path, JSON_SHEET))
    human = read_human_sheet(inputs.human_path)
    sheet, human_names = assemble_sheet(extended, clean, human, n_base)
    log.info("%d rows; %d of %d decisions with facts are in the human sheet", sheet.height,
             clean["decision_id"].is_in(human["decision_id"].implode()).sum(), clean.height)
    base = extended.columns[:n_base]
    dictionary = build_column_dictionary({
        "manifest": [c for c in base if c not in eddy.DIAGNOSTIC_COLUMNS],
        "diagnostic": [c for c in base if c in eddy.DIAGNOSTIC_COLUMNS],
        "clean": list(CLEAN_DOCS),
        "human": list(human_names),
        "raw fact": extended.columns[n_base:],
    }, human_names, read_questions(inputs.facts_report_path))
    return eddy.export_eddy_report(
        {eddy.SHEET_MANIFEST: sheet, SHEET_DICTIONARY: dictionary, **sheets},
        inputs.output_dir, prefix=OUTPUT_PREFIX, dtype_formats=_FORMATS)


def resolve_reports(eddy_report: Path | None, facts_report: Path | None,
                    output_dir: Path) -> tuple[Path, Path]:
    """Return the eddy and facts workbooks, creating what is missing.

    Args:
        eddy_report: Finished eddy report, or None to create one.
        facts_report: Facts report, or None to create one.
        output_dir: Directory new workbooks are written to.

    Returns:
        Paths of the eddy report and of the facts report it was built from.

    Raises:
        ValueError: If only the eddy report is given; a new facts report would
            not be the one it was built from.
    """
    if eddy_report is not None:
        if facts_report is None:
            raise ValueError("--eddy-report needs the --facts-report it was built from")
        return eddy_report, facts_report
    facts_path = eddy.resolve_facts_report(facts_report, output_dir)
    log.info("no --eddy-report given: creating the eddy report first")
    engine = make_engine()
    try:
        return eddy.build_report(eddy.EddyReportInputs(
            manifest_path=Path(settings.REPORT_EDDY_MANIFEST_PATH), facts_report_path=facts_path,
            output_dir=output_dir), engine), facts_path
    finally:
        engine.dispose()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse the command line.

    Args:
        argv: Arguments (default ``sys.argv[1:]``).

    Returns:
        Namespace with eddy_report, facts_report, human_xlsx and output_dir.
    """
    p = argparse.ArgumentParser(description="Eddy report with clean fact columns and the human case sheet.")
    p.add_argument("--eddy-report", type=Path, default=None,
                   help="Finished eddy report; needs --facts-report (default: create it first).")
    p.add_argument("--facts-report", type=Path, default=None,
                   help="Facts report the eddy report was built from (default: create it first).")
    p.add_argument("--human-xlsx", type=Path, default=Path(settings.REPORT_NIKI_HUMAN_XLSX_PATH),
                   help="Human case sheet (default settings.REPORT_NIKI_HUMAN_XLSX_PATH).")
    p.add_argument("--output-dir", type=Path, default=Path(settings.REPORT_PATH),
                   help="Output directory (default settings.REPORT_PATH).")
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Entry point: build the Niki report.

    Args:
        argv: Command-line arguments.

    Returns:
        Process exit code (0 on success).
    """
    args = parse_args(argv)
    eddy_report, facts_report = resolve_reports(args.eddy_report, args.facts_report, args.output_dir)
    path = build_report(NikiReportInputs(
        eddy_report_path=eddy_report, facts_report_path=facts_report,
        human_path=args.human_xlsx, output_dir=args.output_dir))
    log.info("Report written to: %s", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
