"""Compare the ``report_route`` fact with the hand-coded case sheet.

The sheet's ``Report Route`` column labels how a matter reached the Commission.
This tool draws a repeatable sample of labelled decisions and scores the stored
facts against the labels, per route and on the combined label. It only reads
from the database.

Usage (from the repo root):
    .venv/bin/python -m tools.report_route_check --sample-to reports/ids.txt
    .venv/bin/python -m tools.report_route_check --celex-list-file reports/ids.txt \\
        [--csv reports/mismatches.csv]
"""

import argparse
import hashlib
import logging
from pathlib import Path

import polars as pl
from pydantic import BaseModel, Field
from sqlalchemy import Engine, text

from config.settings import settings
from pipelines.rag.pgvector.session import make_engine
from reporting.report_niki_celex_facts import read_human_sheet
from tools.fact_completeness_checker import read_celex_list

logger = logging.getLogger(__name__)

FACT_NAME = "report_route"
SHEET_COLUMN = "Report Route"
ROUTES: tuple[str, ...] = ("Notification", "Complaint", "Commission", "Leniency")
SEPARATOR = ";"
NOT_AVAILABLE = "NA"
MIXED_GROUP = "mixed"
DEFAULT_PER_GROUP = 8

_CORPUS_SQL = text("SELECT DISTINCT celex_id FROM celex_facts.facts")
_ROUTE_SQL = text(
    "SELECT DISTINCT ON (celex_id) celex_id AS decision_id, value_md AS value "
    "FROM celex_facts.facts WHERE name = :name ORDER BY celex_id, created_at DESC"
)


class RouteCounts(BaseModel):
    """Hits and errors of one route."""

    tp: int = Field(default=0, description="Decisions where sheet and fact both name the route")
    fp: int = Field(default=0, description="Decisions where only the fact names the route")
    fn: int = Field(default=0, description="Decisions where only the sheet names the route")


class Mismatch(BaseModel):
    """A decision whose fact differs from the sheet."""

    decision_id: str = Field(description="Decision key")
    expected: str = Field(description="Label of the sheet")
    actual: str = Field(description="Stored fact value")


class RouteScore(BaseModel):
    """Result of comparing the stored facts with the sheet."""

    compared: int = Field(description="Labelled decisions that have a stored fact")
    exact: int = Field(description="Compared decisions with the same set of routes")
    missing: list[str] = Field(description="Labelled decisions without a stored fact")
    per_route: dict[str, RouteCounts] = Field(description="Counts per route")
    mismatches: list[Mismatch] = Field(description="Compared decisions that differ")


def parse_routes(value: str | None) -> frozenset[str]:
    """Split a route label into its routes.

    Args:
        value: Label such as ``Notification;Complaint``, ``NA`` or ``None``.

    Returns:
        The routes regardless of order and spacing; empty when unknown.
    """
    parts = {part.strip() for part in (value or "").split(SEPARATOR)}
    return frozenset(parts - {"", NOT_AVAILABLE})


def sample_decisions(labels: pl.DataFrame, corpus_ids: set[str], per_group: int = DEFAULT_PER_GROUP) -> list[str]:
    """Draw a repeatable sample with each route and mixed routes represented.

    Args:
        labels: Frame with ``decision_id`` and ``route``.
        corpus_ids: Decisions that can be extracted; others are never drawn.
        per_group: Decisions per single route, and for all mixed routes together.

    Returns:
        Decision ids grouped by route; a group may hold fewer than ``per_group``.
    """
    groups: dict[str, list[str]] = {name: [] for name in (*ROUTES, MIXED_GROUP)}
    for decision_id, route in labels.select("decision_id", "route").iter_rows():
        routes = parse_routes(route)
        if decision_id not in corpus_ids or not routes:
            continue
        group = MIXED_GROUP if len(routes) > 1 else next(iter(routes))
        if group in groups:
            groups[group].append(decision_id)
    return [
        decision_id
        for members in groups.values()
        for decision_id in sorted(members, key=lambda i: hashlib.sha256(i.encode()).hexdigest())[:per_group]
    ]


def score(labels: pl.DataFrame, facts: pl.DataFrame) -> RouteScore:
    """Compare stored facts with the sheet's labels.

    Args:
        labels: Frame with ``decision_id`` and ``route``; unlabelled rows are ignored.
        facts: Frame with ``decision_id`` and ``value``, one row per decision.

    Returns:
        The score; a decision without a fact is missing, not wrong.
    """
    stored = dict(facts.select("decision_id", "value").iter_rows())
    counts = {route: RouteCounts() for route in ROUTES}
    missing: list[str] = []
    mismatches: list[Mismatch] = []
    compared = 0
    for decision_id, route in labels.select("decision_id", "route").iter_rows():
        expected = parse_routes(route)
        if not expected:
            continue
        if decision_id not in stored:
            missing.append(decision_id)
            continue
        compared += 1
        actual = parse_routes(stored[decision_id])
        for name, count in counts.items():
            count.tp += name in expected and name in actual
            count.fp += name not in expected and name in actual
            count.fn += name in expected and name not in actual
        if actual != expected:
            mismatches.append(
                Mismatch(decision_id=decision_id, expected=route, actual=stored[decision_id] or NOT_AVAILABLE)
            )
    return RouteScore(
        compared=compared, exact=compared - len(mismatches), missing=missing, per_route=counts, mismatches=mismatches
    )


def load_labels(path: Path) -> pl.DataFrame:
    """Read the route labels of the case sheet.

    Args:
        path: The human case sheet.

    Returns:
        Frame with ``decision_id`` and ``route``.

    Raises:
        ValueError: If the sheet lacks a required column.
    """
    return read_human_sheet(path).select("decision_id", pl.col(SHEET_COLUMN).cast(pl.String).alias("route"))


def fetch_corpus_ids(engine: Engine) -> set[str]:
    """Return the ids of all decisions that hold facts.

    Args:
        engine: Engine on the celex_facts database.

    Returns:
        The decision ids.

    Raises:
        sqlalchemy.exc.SQLAlchemyError: On database failures.
    """
    with engine.connect() as conn:
        return set(conn.execute(_CORPUS_SQL).scalars())


def fetch_routes(engine: Engine) -> pl.DataFrame:
    """Return the latest stored route per decision.

    Args:
        engine: Engine on the celex_facts database.

    Returns:
        Frame with ``decision_id`` and ``value``.

    Raises:
        sqlalchemy.exc.SQLAlchemyError: On database failures.
    """
    with engine.connect() as conn:
        rows = [tuple(row) for row in conn.execute(_ROUTE_SQL, {"name": FACT_NAME})]
    return pl.DataFrame(rows, schema={"decision_id": pl.String, "value": pl.String}, orient="row")


def _log_score(result: RouteScore) -> None:
    """Log the totals, the counts per route and every mismatch."""
    logger.info("compared: %d  exact: %d  missing: %s", result.compared, result.exact, result.missing)
    for route, count in result.per_route.items():
        logger.info("%-13s tp=%d fp=%d fn=%d", route, count.tp, count.fp, count.fn)
    for item in result.mismatches:
        logger.info("%s: sheet %s, fact %s", item.decision_id, item.expected, item.actual)


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--sample-to", type=Path, help="Write a sample of labelled decision ids to this file")
    mode.add_argument("--celex-list-file", type=Path, help="Score these decisions, one id per line")
    parser.add_argument("--csv", type=Path, help="Write the mismatches to this CSV")
    parser.add_argument("--human-xlsx", type=Path, default=Path(settings.REPORT_NIKI_HUMAN_XLSX_PATH),
                        help="Human case sheet (default settings.REPORT_NIKI_HUMAN_XLSX_PATH)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """Draw a sample or score stored facts.

    Args:
        argv: Command-line arguments; ``None`` reads ``sys.argv``.

    Raises:
        OSError: If a file cannot be read or written.
        sqlalchemy.exc.SQLAlchemyError: On database failures.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = _parse_args(argv)
    labels = load_labels(args.human_xlsx)
    engine = make_engine()
    if args.sample_to:
        ids = sample_decisions(labels, fetch_corpus_ids(engine))
        args.sample_to.write_text("\n".join(ids) + "\n", encoding="utf-8")
        logger.info("wrote %d ids to %s", len(ids), args.sample_to)
        return
    wanted = read_celex_list(args.celex_list_file)
    result = score(labels.filter(pl.col("decision_id").is_in(wanted)), fetch_routes(engine))
    _log_score(result)
    if args.csv:
        pl.DataFrame([m.model_dump() for m in result.mismatches],
                     schema=dict.fromkeys(Mismatch.model_fields, pl.String)).write_csv(args.csv)
        logger.info("wrote %s", args.csv)


if __name__ == "__main__":
    main()
