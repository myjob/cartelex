"""Contract tests for the callers of ``HybridSearch.search``.

Regression: ``rag_search_in_case`` and the provenance fallback search kept
passing a ``keyword=`` argument after ``HybridSearch.search`` dropped it, so
both raised ``TypeError`` at runtime and swallowed it.  A bare ``MagicMock``
accepts any argument, so these tests autospec the real class: a call that does
not fit its signature fails here.
"""

import unittest
from unittest.mock import MagicMock, create_autospec

from extract.rag.hybrid_search import HybridSearch
from pipelines.agent_dspy.dspy_signature import RetrievalStep
from pipelines.agent_dspy.retrieval_dispatch import _ToolDispatcher
from pipelines.agent_dspy.retrieval_provenance import _collect_fallback_references

_CELEX = "CELEX-31991D0562"


def _searcher_returning_one_chunk() -> MagicMock:
    """Build a searcher bound to the real ``HybridSearch`` signature.

    Returns:
        An autospecced ``HybridSearch`` whose ``search`` yields one chunk.
    """
    chunk = MagicMock()
    chunk.id = "chunk-1"
    chunk.doc_pos = 7
    chunk.chunk = "The Commission imposed a fine."
    searcher = create_autospec(HybridSearch, instance=True)
    searcher.search.return_value = [chunk]
    return searcher


class TestHybridSearcherContract(unittest.TestCase):
    """Every caller must fit the signature of the injected ``HybridSearch``."""

    def test_rag_search_in_case_returns_chunks(self) -> None:
        searcher = _searcher_returning_one_chunk()
        dispatcher = _ToolDispatcher(
            sql_store=MagicMock(),
            kb_searcher=MagicMock(),
            aggregator=MagicMock(),
            hybrid_searcher=searcher,
            doc_searcher=MagicMock(),
        )

        result = dispatcher.dispatch(
            RetrievalStep(
                step_id=1,
                tool="rag_search_in_case",
                query="fines",
                case_id=_CELEX,
                rationale="case-scoped search",
            )
        )

        self.assertIn("The Commission imposed a fine.", result.text)
        searcher.search.assert_called_once_with(
            celex_id=_CELEX, query="fines", top_k=15
        )

    def test_provenance_fallback_search_returns_references(self) -> None:
        searcher = _searcher_returning_one_chunk()
        value = "The undertakings fixed prices."

        rows = _collect_fallback_references(
            _CELEX, ["case_summary"], {"case_summary": value}, searcher
        )

        self.assertEqual([row.chunk_id for row in rows], ["chunk-1"])
        searcher.search.assert_called_once_with(
            celex_id=_CELEX, query=value, top_k=3
        )


if __name__ == "__main__":
    unittest.main()
