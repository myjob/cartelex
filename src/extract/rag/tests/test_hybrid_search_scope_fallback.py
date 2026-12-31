"""Unit tests for the scope-empty fallback in HybridSearch (#366).

Bug
---
A section-scoped fact (``section_scope: [operative]``) retrieves nothing when
the section classifier found no chunk of that type in the decision: 9
decisions (Visa ``37860_629_1``, Deutsche Telekom ``39523_5272_13``, Teva
``AT_40588_6339`` ...) have no ``operative`` chunk, so their scoped facts were
stored as ``[]`` without any log line.

Fix
---
When ``section_types`` is set and both legs return no chunks, ``search`` logs
a warning and repeats the search without a scope. A scope with any hit is
never widened.
"""

import unittest
from unittest.mock import MagicMock

from extract.rag.hybrid_search import HybridSearch
from extract.rag.models.chunk_vo import ChunkVo, RankedChunkVo

CELEX = "37860_629_1"
SCOPE = ["operative"]


def _chunk(chunk_id: str, origin: str, doc_pos: int) -> ChunkVo:
    """Build a ChunkVo with the fields HybridSearch reads."""
    return ChunkVo(
        id=chunk_id,
        celex_id=CELEX,
        chunk=f"text {chunk_id}",
        origin=origin,
        similarity=0.8,
        doc_pos=doc_pos,
    )


def _ranker() -> MagicMock:
    """A ranker that keeps the pool order and scores every chunk 0.5."""
    ranker = MagicMock()
    ranker.rank_chunkvo.side_effect = lambda query, chunks, top_k=None: [
        RankedChunkVo(**c.model_dump(), score=0.5, base_score=0.5) for c in chunks
    ][: top_k or None]
    return ranker


class TestScopeEmptyFallback(unittest.TestCase):
    """Scoped searches without any hit are retried over the whole document."""

    def _hybrid(self, scoped_fts, scoped_dense, unscoped_chunk):
        """Wire a HybridSearch whose repo answers per ``section_types``.

        Args:
            scoped_fts: FTS chunks returned for the scoped call.
            scoped_dense: Dense chunks returned for the scoped call.
            unscoped_chunk: The single chunk both legs return unscoped.

        Returns:
            The HybridSearch and its mocked repo.
        """
        repo = MagicMock()
        repo.websearch_search_in_celex.side_effect = (
            lambda celex_id, query, hits, section_types=None:
            scoped_fts if section_types else [unscoped_chunk]
        )
        repo.semantic_search_in_celex.side_effect = (
            lambda celex_id, query_embedding, hits, section_types=None:
            scoped_dense if section_types else [unscoped_chunk]
        )
        repo.select_closing_chunks.return_value = []
        return HybridSearch(repo=repo, ranker=_ranker(), embed_query=lambda q: [0.0]), repo

    def test_scoped_search_with_no_hits_retries_unscoped(self):
        """Both legs empty under the scope: the unscoped chunk is returned."""
        article = _chunk("art-1", "pgvector_fts", doc_pos=118)
        hybrid, repo = self._hybrid([], [], article)

        result = hybrid.search(celex_id=CELEX, query="infringement?", top_k=5, section_types=SCOPE)

        self.assertEqual([c.id for c in result], ["art-1"])
        scopes = [c.kwargs["section_types"] for c in repo.websearch_search_in_celex.call_args_list]
        self.assertEqual(scopes, [SCOPE, None])
        repo.select_closing_chunks.assert_called_once()

    def test_scoped_search_with_dense_hits_does_not_fall_back(self):
        """One leg with hits keeps the scope: no second search, no tail."""
        scoped = _chunk("op-1", "pgvector_semantic", doc_pos=40)
        hybrid, repo = self._hybrid([], [scoped], _chunk("other", "pgvector_fts", 1))

        result = hybrid.search(celex_id=CELEX, query="infringement?", top_k=5, section_types=SCOPE)

        self.assertEqual([c.id for c in result], ["op-1"])
        self.assertEqual(repo.websearch_search_in_celex.call_count, 1)
        repo.select_closing_chunks.assert_not_called()

    def test_fallback_logs_warning(self):
        """The fallback is visible in the log with the celex_id and scope."""
        hybrid, _ = self._hybrid([], [], _chunk("art-1", "pgvector_fts", 118))

        with self.assertLogs("extract.rag.hybrid_search", "WARNING") as logs:
            hybrid.search(celex_id=CELEX, query="q", top_k=5, section_types=SCOPE)

        self.assertTrue(any(CELEX in line and "operative" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
