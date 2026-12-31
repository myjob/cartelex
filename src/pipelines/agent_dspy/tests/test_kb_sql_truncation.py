"""kb_sql row cap: trimmed results say so; database refusals become evidence (#337).

The aggregator (database boundary) is stubbed; no database is needed.
"""

import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy.exc import OperationalError

from pipelines.agent_dspy.dspy_signature import RetrievalStep
from pipelines.agent_dspy.retrieval_dispatch import _ToolDispatcher

_MARKER = "[kb_sql] truncated at 3 rows; the list is incomplete."


def _dispatcher(aggregator: MagicMock) -> _ToolDispatcher:
    """Build a dispatcher whose only real collaborator is ``aggregator``.

    Args:
        aggregator: Stub returning kb_sql rows.

    Returns:
        The dispatcher; case-title lookups resolve to nothing.
    """
    sql_store = MagicMock()
    sql_store.select_fact4celex.return_value = []
    return _ToolDispatcher(
        sql_store=sql_store,
        kb_searcher=MagicMock(),
        aggregator=aggregator,
        hybrid_searcher=MagicMock(),
        doc_searcher=MagicMock(),
    )


def _kb_sql_step() -> RetrievalStep:
    """Return a kb_sql step with a valid statement."""
    return RetrievalStep(
        step_id=1,
        tool="kb_sql",
        query="SELECT celex_id FROM celex_facts.facts",
        rationale="r",
    )


def _rows(n: int) -> list[dict]:
    """Return ``n`` rows with distinct celex_ids C0..C{n-1}."""
    return [{"celex_id": f"C{i}"} for i in range(n)]


@patch("pipelines.agent_dspy.retrieval_dispatch.settings.KB_SQL_MAX_ROWS", 3)
class TestKbSqlTruncation(unittest.TestCase):
    """The dispatcher shows KB_SQL_MAX_ROWS rows and flags anything beyond."""

    def test_exact_cap_not_marked(self) -> None:
        """Exactly the cap is a complete result."""
        aggregator = MagicMock()
        aggregator.aggregate_facts.return_value = _rows(3)
        result = _dispatcher(aggregator).dispatch(_kb_sql_step())
        self.assertEqual(result.text.count("'celex_id'"), 3)
        self.assertNotIn("truncated", result.text)

    def test_over_cap_marked_and_trimmed(self) -> None:
        """One row past the cap is cut and the evidence says the list is incomplete."""
        aggregator = MagicMock()
        aggregator.aggregate_facts.return_value = _rows(4)
        result = _dispatcher(aggregator).dispatch(_kb_sql_step())
        self.assertEqual(result.text.count("'celex_id'"), 3)
        self.assertTrue(result.text.startswith(_MARKER), result.text)
        self.assertEqual(result.celex_ids, ["C0", "C1", "C2"])

    def test_db_error_becomes_error_evidence(self) -> None:
        """A statement timeout reaches the planner as an [error] line."""
        aggregator = MagicMock()
        aggregator.aggregate_facts.side_effect = OperationalError(
            "SELECT pg_sleep(60)",
            None,
            Exception("canceling statement due to statement timeout"),
        )
        result = _dispatcher(aggregator).dispatch(_kb_sql_step())
        self.assertTrue(result.text.startswith("[error]"), result.text)
        self.assertIn("statement timeout", result.text)


class TestKbSqlTruncationAtRealCap(unittest.TestCase):
    """At the configured cap the marker must survive the per-step text budget."""

    def test_marker_survives_evidence_cut(self) -> None:
        """500 realistic rows exceed 12,000 characters; the marker still shows."""
        cap = 500
        rows = [{"celex_id": f"CELEX-31980D{i:04d}"} for i in range(cap + 1)]
        aggregator = MagicMock()
        aggregator.aggregate_facts.return_value = rows
        with patch(
            "pipelines.agent_dspy.retrieval_dispatch.settings.KB_SQL_MAX_ROWS", cap
        ):
            result = _dispatcher(aggregator).dispatch(_kb_sql_step())
        self.assertIn("... [truncated]", result.text)  # the step budget did cut
        self.assertIn(f"truncated at {cap} rows; the list is incomplete.", result.text)


if __name__ == "__main__":
    unittest.main()
