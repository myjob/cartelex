"""Unit tests for construction and ``add_documents`` of ``CelexPGVector``.

Run with:
    PYTHONPATH=src .venv/bin/python -m unittest pipelines.rag.pgvector.tests.test_celex_pgvector_store
"""

import re
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

from pipelines.rag.pgvector import celex_pgvector
from pipelines.rag.pgvector.celex_pgvector import (
    CelexPGVector,
    CelexPGVectorPgBookQwen3,
    CelexPGVectorPgQwen,
)
from pipelines.utils.rag_types import Document

SRC = Path(__file__).resolve().parents[4]


def _store(cls: type[CelexPGVector] = CelexPGVectorPgQwen) -> CelexPGVector:
    """Build a store whose engine and schema set-up are stubbed."""
    embeddings = MagicMock()
    embeddings.embed_documents.side_effect = lambda texts: [[float(len(t))] for t in texts]
    with (
        patch.object(celex_pgvector, "create_engine"),
        patch.object(cls, "_create_vector_extension"),
        patch.object(cls, "_create_tables"),
        patch.object(cls, "_create_collection"),
    ):
        return cls(embeddings=embeddings, connection="postgresql://x/y", collection_name="c")


class AddDocumentsTests(unittest.TestCase):
    """Documents are embedded once and handed to ``add_embeddings``."""

    def setUp(self) -> None:
        self.store = _store()
        self.session = MagicMock()
        self.session.execute.return_value.all.return_value = []
        factory = patch.object(self.store, "_make_sync_session")
        factory.start().return_value.__enter__.return_value = self.session
        self.addCleanup(factory.stop)

    def test_add_documents_embeds_and_inserts(self) -> None:
        """One embedding call, one insert, generated ids."""
        ids = self.store.add_documents(
            [Document(page_content="one"), Document(page_content="three")])
        self.store.embeddings.embed_documents.assert_called_once_with(["one", "three"])
        self.assertEqual(len({uuid.UUID(id_) for id_ in ids}), 2)
        params = self.session.execute.call_args.args[0].compile().params
        self.assertEqual((params["document_m0"], params["document_m1"]), ("one", "three"))
        self.assertEqual((params["embedding_m0"], params["embedding_m1"]), ([3.0], [5.0]))
        self.session.commit.assert_called_once()

    def test_add_documents_keeps_given_ids(self) -> None:
        """Only missing ids are generated."""
        first, second = self.store.add_documents(
            [Document(id="a", page_content="one"), Document(page_content="two")])
        self.assertEqual(first, "a")
        uuid.UUID(second)

    def test_add_documents_empty_list(self) -> None:
        """Nothing to add means no call to the embedding server."""
        self.assertEqual(self.store.add_documents([]), [])
        self.store.embeddings.embed_documents.assert_not_called()


class StoreSetupTests(unittest.TestCase):
    """Construction of the store."""

    def test_startup_order(self) -> None:
        """The tables need the extension, the collection needs the tables."""
        calls: list[str] = []
        steps = ("_create_vector_extension", "_create_tables", "_create_collection")
        with patch.object(celex_pgvector, "create_engine") as create_engine:
            patchers = [
                patch.object(CelexPGVectorPgQwen, step,
                             side_effect=lambda step=step: calls.append(step))
                for step in steps
            ]
            for patcher in patchers:
                patcher.start()
                self.addCleanup(patcher.stop)
            CelexPGVectorPgQwen(
                embeddings=MagicMock(), connection="postgresql://x/y",
                collection_name="c", engine_args={"pool_size": 1})
        create_engine.assert_called_once_with("postgresql://x/y", pool_size=1)
        self.assertEqual(calls, list(steps))

    def test_store_classes_use_their_tables(self) -> None:
        """Each store writes to its own table."""
        for cls, table in (
            (CelexPGVectorPgQwen, "pg_embedding_qwen"),
            (CelexPGVectorPgBookQwen3, "pg_embedding_book_qwen"),
        ):
            with self.subTest(table=table):
                self.assertEqual(_store(cls).EmbeddingStore.__tablename__, table)

    def test_no_langchain_import(self) -> None:
        """LangChain and langsmith stay out of the source tree."""
        pattern = re.compile(r"^\s*(?:import|from) (?:langchain|langsmith)", re.MULTILINE)
        offenders = [
            str(path.relative_to(SRC)) for path in SRC.rglob("*.py")
            if pattern.search(path.read_text(encoding="utf-8", errors="replace"))
        ]
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
