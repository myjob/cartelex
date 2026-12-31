"""Read-only execution of planner-written ``kb_sql`` statements (#337).

The ``kb_sql`` tool runs SQL the planner LLM wrote. Safety is enforced by the
database, not by parsing: the engine logs in as ``celex_qa_ro`` (SELECT on the
advertised relations only, read-only transactions, statement timeout) and opens
every connection read-only. The row cap is applied by the driver on a
server-side cursor, so a ``LIMIT`` hidden in a subquery cannot lift it and rows
past the cap stay in the database.
"""

import logging
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from pipelines.rag.pgvector.session import make_engine

logger = logging.getLogger(__name__)


def make_readonly_engine(db_url: str) -> Engine:
    """Build the engine for ``kb_sql`` from the read-only QA login.

    Args:
        db_url: Connection string of the ``celex_qa_ro`` login, normally
            ``settings.QA_READONLY_DATABASE_URL``.

    Returns:
        An engine whose connections run in read-only transactions.

    Raises:
        ValueError: If ``db_url`` is empty, so the backend never falls back to
            the application login.
    """
    if not db_url:
        raise ValueError(
            "QA_READONLY_DATABASE_URL is not set; kb_sql needs the read-only "
            "celex_qa_ro login (see migrate_db_roles_least_privilege.sql)."
        )
    return make_engine(db_url).execution_options(postgresql_readonly=True)


class FactAggregator:
    """Runs ``kb_sql`` statements and returns at most ``fetch_limit`` rows.

    Satisfies the ``CrossCaseAggregator`` protocol.

    Attributes:
        engine: Engine of the read-only QA login.
        fetch_limit: Most rows returned per statement. Callers pass one more
            than they show, so they can tell that the result was cut.
    """

    engine: Engine
    fetch_limit: int

    def __init__(self, engine: Engine, fetch_limit: int) -> None:
        """Store the injected engine and the row cap.

        Args:
            engine: Engine from :func:`make_readonly_engine`.
            fetch_limit: Most rows to fetch per statement.
        """
        self.engine = engine
        self.fetch_limit = fetch_limit

    def aggregate_facts(self, sql: str) -> list[dict[str, Any]]:
        """Execute ``sql`` and return its first ``fetch_limit`` rows.

        Args:
            sql: A single SELECT/WITH statement, already shape-checked.

        Returns:
            Rows as dicts keyed by column name.

        Raises:
            sqlalchemy.exc.DBAPIError: When the database refuses the statement
                (missing grant, read-only violation, statement timeout).
        """
        # stream_results opens a server-side cursor, so rows past the cap
        # never leave the database (a client-side cursor would load the whole
        # result before fetchmany runs).
        with self.engine.connect() as conn:
            result = conn.execution_options(stream_results=True).execute(text(sql))
            columns = list(result.keys())
            return [dict(zip(columns, row)) for row in result.fetchmany(self.fetch_limit)]
