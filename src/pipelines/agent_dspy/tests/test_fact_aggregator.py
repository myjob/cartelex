"""Unit tests for the read-only kb_sql aggregator (#337).

The engine is the system boundary and is mocked; no database is needed.
"""

import unittest
from unittest.mock import MagicMock, patch

from pipelines.agent_dspy.fact_aggregator import FactAggregator, make_readonly_engine


def _engine_returning(columns: list[str], rows: list[tuple]) -> MagicMock:
    """Build a mock engine whose connection yields ``rows`` through fetchmany.

    Args:
        columns: Result column names.
        rows: Every row the statement would produce.

    Returns:
        A mock engine; ``engine.result`` is the mocked cursor result.
    """
    result = MagicMock()
    result.keys.return_value = columns
    result.fetchmany.side_effect = lambda size: rows[:size]
    result.fetchall.side_effect = AssertionError("fetchall must not be used")
    conn = MagicMock()
    conn.execute.return_value = result
    conn.execution_options.return_value = conn
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value = conn
    engine.result = result
    return engine


class TestFactAggregator(unittest.TestCase):
    """Rows come back as dicts and never more than ``fetch_limit``."""

    def test_returns_rows_as_dicts(self) -> None:
        """Each row is keyed by its column name."""
        engine = _engine_returning(["celex_id", "n"], [("A", 1), ("B", 2)])
        rows = FactAggregator(engine, fetch_limit=10).aggregate_facts("SELECT 1")
        self.assertEqual(rows, [{"celex_id": "A", "n": 1}, {"celex_id": "B", "n": 2}])

    def test_uses_fetchmany_with_limit(self) -> None:
        """The cap is applied by the driver, once, with the configured size."""
        engine = _engine_returning(["n"], [(1,), (2,)])
        FactAggregator(engine, fetch_limit=7).aggregate_facts("SELECT 1")
        engine.result.fetchmany.assert_called_once_with(7)
        engine.result.fetchall.assert_not_called()

    def test_streams_results_server_side(self) -> None:
        """A server-side cursor keeps rows past the cap in the database.

        With the default client-side cursor the whole result crosses the wire
        before fetchmany runs, so a cross join could exhaust the backend's
        memory although only the cap reaches the planner.
        """
        engine = _engine_returning(["n"], [(1,)])
        FactAggregator(engine, fetch_limit=5).aggregate_facts("SELECT 1")
        conn = engine.connect.return_value.__enter__.return_value
        conn.execution_options.assert_called_once_with(stream_results=True)

    def test_cap_applies_when_limit_only_in_subquery(self) -> None:
        """A LIMIT hidden in a subquery no longer lets rows past the cap."""
        engine = _engine_returning(["celex_id"], [(f"C{i}",) for i in range(900)])
        sql = "SELECT * FROM (SELECT celex_id FROM celex_facts.facts LIMIT 900) s"
        rows = FactAggregator(engine, fetch_limit=501).aggregate_facts(sql)
        self.assertEqual(len(rows), 501)


class TestMakeReadonlyEngine(unittest.TestCase):
    """The QA engine is read-only and refuses to start without its URL."""

    def test_empty_url_raises(self) -> None:
        """An unset QA URL is a startup error naming the setting."""
        with self.assertRaises(ValueError) as ctx:
            make_readonly_engine("")
        self.assertIn("QA_READONLY_DATABASE_URL", str(ctx.exception))

    def test_engine_is_readonly(self) -> None:
        """Connections are opened with postgresql_readonly=True."""
        with patch("pipelines.agent_dspy.fact_aggregator.make_engine") as make:
            base = MagicMock()
            make.return_value = base
            engine = make_readonly_engine("postgresql+psycopg://u:p@h:1/d")
        make.assert_called_once_with("postgresql+psycopg://u:p@h:1/d")
        base.execution_options.assert_called_once_with(postgresql_readonly=True)
        self.assertIs(engine, base.execution_options.return_value)


if __name__ == "__main__":
    unittest.main()
