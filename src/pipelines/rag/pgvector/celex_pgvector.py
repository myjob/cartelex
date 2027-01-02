"""
Vector store for Celex document and book embeddings.

This module owns `CelexPGVector` and its ORM models, which are registered under
a dedicated `VectorBase`. The store only writes; searches go through
`ChunkRepository`. The table names `langchain_pg_collection` and
`langchain_pg_embedding` date from the former LangChain base class.

Session management: `CelexPGVector` has its own engine and session factory and
does not use the shared `session.py` factory.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import (
    Any,
    List,
    Optional,
    Tuple,
    Sequence
)
from typing import cast as typing_cast

import sqlalchemy
from sqlalchemy import DateTime, Engine, Integer, String, create_engine, func, select
from sqlalchemy.dialects.postgresql import JSONB, UUID, JSON
from sqlalchemy.orm import Session, declarative_base, deferred, relationship, scoped_session, sessionmaker
from pgvector.sqlalchemy import Vector

from sqlalchemy.dialects.postgresql import insert

from pipelines.rag.pgvector.session import column_exists, warn_once
from pipelines.utils.rag_types import Document, Embeddings

logger = logging.getLogger(__name__)

_LINEAGE_MIGRATION = "src/pipelines/rag/pgvector/migrate_document_lineage.sql"

# Serialises concurrent CREATE EXTENSION calls. The key is the one LangChain
# used, so old and new processes still exclude each other.
_CREATE_EXTENSION = sqlalchemy.text(
    "SELECT pg_advisory_xact_lock(1573678846307946496);"
    "CREATE EXTENSION IF NOT EXISTS vector;"
)

# Separate declarative base for the vector-store models.
# See module docstring for why this is distinct from models.Base.
VectorBase = declarative_base()

class CollectionStore(VectorBase):
    """Collection store."""

    __tablename__ = "langchain_pg_collection"
    __table_args__ = {"extend_existing": True}

    uuid = sqlalchemy.Column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name = sqlalchemy.Column(sqlalchemy.String, nullable=False, unique=True)
    cmetadata = sqlalchemy.Column(JSON)

    embeddings = relationship(
        "CelexEmbeddingStore",
        back_populates="collection",
        passive_deletes=True,
    )



    @classmethod
    def get_by_name(
        cls, session: Session, name: str
    ) -> Optional["CollectionStore"]:
        return (
            session.query(cls)
            .filter(typing_cast(sqlalchemy.Column, cls.name) == name)
            .first()
        )

    @classmethod
    def get_or_create(
        cls,
        session: Session,
        name: str,
        cmetadata: Optional[dict] = None,
    ) -> Tuple["CollectionStore", bool]:
        created = False
        collection = cls.get_by_name(session, name)
        if collection:
            return collection, created

        collection = cls(name=name, cmetadata=cmetadata)
        session.add(collection)
        session.commit()
        created = True
        return collection, created

class CelexEmbeddingStore(VectorBase):
    """Custom Embedding store with specific columns."""

    __tablename__ = "langchain_pg_embedding"
    
    # Override table args to drop existing constraints if needed or add new ones
    # We might need to handle migration manually if the table already exists with different schema
    __table_args__ = {"extend_existing": True}

    id = sqlalchemy.Column(sqlalchemy.String, primary_key=True)

    collection_id = sqlalchemy.Column(
        UUID(as_uuid=True),
        sqlalchemy.ForeignKey(
            f"{CollectionStore.__tablename__}.uuid",
            ondelete="CASCADE",
        ),
    )
    collection = relationship(CollectionStore, back_populates="embeddings")

    # Use generic Vector type to allow class to be defined at module level without fixed dimension
    embedding = sqlalchemy.Column(Vector)
    document = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    cmetadata = sqlalchemy.Column(JSONB, nullable=True)

    # Custom Columns
    celex_id = sqlalchemy.Column(String, nullable=True, index=True)
    doc_type = sqlalchemy.Column(String, nullable=True)
    token_count = sqlalchemy.Column(Integer, nullable=True)
    path = sqlalchemy.Column(String, nullable=True)
    chunk_hash = sqlalchemy.Column(String, nullable=True, index=True)
    doc_pos = sqlalchemy.Column(Integer, nullable=True)
    ingestion_timestamp = sqlalchemy.Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

class PgEmbeddingQwenStore(VectorBase):
    """Embedding store for Qwen3 vectors in ``pg_embedding_qwen`` (no collection FK)."""

    __tablename__ = "pg_embedding_qwen"
    __table_args__ = {"extend_existing": True}

    id = sqlalchemy.Column(sqlalchemy.String, primary_key=True)

    # Kept for schema compatibility but NOT a FK to langchain_pg_collection.
    collection_id = sqlalchemy.Column(UUID(as_uuid=True), nullable=True)

    embedding = sqlalchemy.Column(Vector)
    document = sqlalchemy.Column(sqlalchemy.String, nullable=True)
    cmetadata = sqlalchemy.Column(JSONB, nullable=True)

    celex_id = sqlalchemy.Column(String, nullable=True, index=True)
    doc_type = sqlalchemy.Column(String, nullable=True)
    token_count = sqlalchemy.Column(Integer, nullable=True)
    path = sqlalchemy.Column(String, nullable=True)
    chunk_hash = sqlalchemy.Column(String, nullable=True, index=True)
    doc_pos = sqlalchemy.Column(Integer, nullable=True)
    # Written by the backfill batches (Main_classify_sections /
    # Main_enrich_chunk_context), never by ingest; deliberately excluded from
    # the add_embeddings upsert set_ so a re-ingest cannot null them out.
    context_prefix = sqlalchemy.Column(sqlalchemy.Text, nullable=True)
    section_type = sqlalchemy.Column(String, nullable=True, index=True)
    ingestion_timestamp = sqlalchemy.Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    # Source document (document_registry), added by migrate_document_lineage.sql.
    # Deferred so no ORM SELECT names it (searches work before the migration);
    # add_embeddings writes it only after probing that the column exists.
    document_id = deferred(sqlalchemy.Column(String, nullable=True))


class PgEmbeddingBookQwen3Store(VectorBase):
    """Embedding store for book-section vectors in ``pg_embedding_book_qwen``.

    Promoted columns mirror ``BookNode`` fields written into ``Document.metadata``
    by ``BookMarkdownIngestor``.  There is no ``celex_id``; books are identified
    by ``book_name``.
    """

    __tablename__ = "pg_embedding_book_qwen"
    __table_args__ = {"extend_existing": True}

    id = sqlalchemy.Column(String, primary_key=True)
    collection_id = sqlalchemy.Column(
        UUID(as_uuid=True),
        sqlalchemy.ForeignKey(
            f"{CollectionStore.__tablename__}.uuid",
            ondelete="CASCADE",
        ),
        nullable=True,
    )
    collection = relationship(CollectionStore, foreign_keys=[collection_id])
    embedding = sqlalchemy.Column(Vector)
    document = sqlalchemy.Column(String, nullable=True)
    cmetadata = sqlalchemy.Column(JSONB, nullable=True)
    book_name = sqlalchemy.Column(String, nullable=True, index=True)
    doc_type = sqlalchemy.Column(String, nullable=True)
    token_count = sqlalchemy.Column(Integer, nullable=True)
    path = sqlalchemy.Column(String, nullable=True)
    level = sqlalchemy.Column(Integer, nullable=True, index=True)
    title = sqlalchemy.Column(String, nullable=True)
    text_line = sqlalchemy.Column(Integer, nullable=True)
    source = sqlalchemy.Column(String, nullable=True)
    chunk_hash = sqlalchemy.Column(String, nullable=True, index=True)
    ingestion_timestamp = sqlalchemy.Column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    doc_pos = sqlalchemy.Column(Integer, nullable=True)


class CelexPGVector:
    """Embeds documents and writes them to a pgvector table, skipping duplicates."""

    #: ORM model of the table this store writes to.
    _EMBEDDING_STORE: type = CelexEmbeddingStore

    def __init__(
        self,
        embeddings: Embeddings,
        *,
        connection: str | Engine,
        collection_name: str,
        engine_args: dict[str, Any] | None = None,
    ) -> None:
        """Connect and create the extension, tables and collection if missing.

        Args:
            embeddings: Embeds the document texts.
            connection: Database URL, or an engine to share.
            collection_name: Collection that new rows belong to.
            engine_args: Arguments for ``create_engine``; ignored for an engine.

        Raises:
            sqlalchemy.exc.SQLAlchemyError: If the database cannot be set up.
        """
        self.embeddings = embeddings
        self.collection_name = collection_name
        self.EmbeddingStore = self._EMBEDDING_STORE
        self._engine = (
            connection if isinstance(connection, Engine)
            else create_engine(connection, **(engine_args or {}))
        )
        self._session_maker = scoped_session(sessionmaker(bind=self._engine))
        self._create_vector_extension()
        self._create_tables()
        self._create_collection()

    def _create_vector_extension(self) -> None:
        """Create the ``vector`` extension unless it exists."""
        with self._engine.connect() as connection:
            connection.execute(_CREATE_EXTENSION)
            connection.commit()

    def _create_tables(self) -> None:
        """Create the vector tables that do not exist yet."""
        with self._make_sync_session() as session:
            VectorBase.metadata.create_all(session.get_bind())
            session.commit()

    def _create_collection(self) -> None:
        """Create the collection row unless it exists."""
        with self._make_sync_session() as session:
            CollectionStore.get_or_create(session, self.collection_name)
            session.commit()

    @contextmanager
    def _make_sync_session(self) -> Iterator[Session]:
        """Open a session on the store's engine and close it afterwards."""
        with self._session_maker() as session:
            yield session

    def get_collection(self, session: Session) -> CollectionStore | None:
        """Return the store's collection row.

        Args:
            session: Open session.

        Returns:
            The collection, or None if it does not exist.
        """
        return CollectionStore.get_by_name(session, self.collection_name)

    #: Metadata key (and promoted column) that, together with ``chunk_hash``,
    #: identifies a chunk for deduplication: ``celex_id`` for decision chunks,
    #: ``book_name`` for book sections (see ``CelexPGVectorPgBookQwen3``).
    _DEDUP_KEY_FIELD: str = "celex_id"
    #: Metadata keys promoted to their own columns on insert.
    #: ``section_type`` / ``context_prefix`` are deliberately absent: the backfill batches write them after ingest,
    #: and an id-collision re-ingest must not reset them to NULL.
    _PROMOTED_COLUMNS: tuple[str, ...] = (
        "doc_type", "token_count", "path", "chunk_hash", "doc_pos",
    )
    #: Metadata key promoted to a lineage column of the same name, or None when
    #: the store's table has none. Unlike ``_PROMOTED_COLUMNS`` it is never
    #: kept in ``cmetadata`` and is written only once the column is probed.
    _LINEAGE_COLUMN: str | None = None
    #: Metadata key that carries the lineage value on every input chunk.
    _LINEAGE_KEY: str = "document_id"
    def add_documents(self, documents: list[Document]) -> list[str]:
        """Embed documents and add them to the store.

        Args:
            documents: Documents to add; a missing ``id`` is generated.

        Returns:
            The ids of all input documents, skipped duplicates included.

        Raises:
            ValueError: If the collection does not exist.
        """
        if not documents:
            return []
        texts = [document.page_content for document in documents]
        return self.add_embeddings(
            texts=texts,
            embeddings=self.embeddings.embed_documents(texts),
            metadatas=[document.metadata for document in documents],
            ids=[document.id for document in documents],
        )

    def add_embeddings(
        self,
        texts: Sequence[str],
        embeddings: List[List[float]],
        metadatas: Optional[List[dict]] = None,
        ids: Optional[List[str | None]] = None,
    ) -> List[str]:
        """Add embeddings, promoting metadata to columns and skipping duplicates.

        A chunk whose ``(_DEDUP_KEY_FIELD, chunk_hash)`` signature already
        exists in the collection is skipped rather than re-inserted; an id
        collision on a new chunk upserts the row.

        The ``document_id`` metadata key is stripped from ``cmetadata`` and
        written to ``_LINEAGE_COLUMN`` when the store has one and the column
        exists (probed once per store; absence logs one warning per process
        and the chunks are written without it). An id-collision upsert keeps
        a stored ``document_id`` when the new one is NULL.

        Args:
            texts: Document text chunks.
            embeddings: Pre-computed embedding vectors.
            metadatas: Per-chunk metadata dicts; the dedup key and the
                promoted columns are read from here.
            ids: Optional explicit ids; UUIDs are generated for any ``None``.

        Returns:
            The ids of every input chunk (skipped ones included).

        Raises:
            ValueError: If the collection does not exist.
        """
        key_field = self._DEDUP_KEY_FIELD
        if ids is None:
            ids_ = [str(uuid.uuid4()) for _ in texts]
        else:
            ids_ = [id_ if id_ is not None else str(uuid.uuid4()) for id_ in ids]
        if not metadatas:
            metadatas = [{} for _ in texts]

        with self._make_sync_session() as session:
            collection = self.get_collection(session)
            if not collection:
                raise ValueError("Collection not found")

            lineage_key = self._LINEAGE_KEY
            input_records = [
                {
                    "text": text,
                    "metadata": {
                        k: v for k, v in (metadata or {}).items() if k != lineage_key
                    },
                    "document_id": (metadata or {}).get(lineage_key),
                    "embedding": embedding,
                    "id": id_,
                    "key": (metadata or {}).get(key_field),
                    "chunk_hash": (metadata or {}).get("chunk_hash"),
                }
                for text, metadata, embedding, id_ in zip(texts, metadatas, embeddings, ids_)
            ]

            # Existing signatures for every key value involved, in one query.
            existing_signatures: set[tuple[Any, str]] = set()
            involved_keys = {r["key"] for r in input_records if r["key"] and r["chunk_hash"]}
            if involved_keys:
                key_column = getattr(self.EmbeddingStore, key_field)
                stmt_exist = select(key_column, self.EmbeddingStore.chunk_hash).where(
                    self.EmbeddingStore.collection_id == collection.uuid,
                    key_column.in_(involved_keys),
                )
                for row in session.execute(stmt_exist).all():
                    if row.chunk_hash:
                        existing_signatures.add((row[0], row.chunk_hash))

            lineage_column = self._LINEAGE_COLUMN
            write_lineage = (
                lineage_column is not None
                and any(r["document_id"] is not None for r in input_records)
                and self._has_lineage_column(session)
            )

            data = []
            skipped_count = 0
            for r in input_records:
                if (
                    r["key"]
                    and r["chunk_hash"]
                    and (r["key"], r["chunk_hash"]) in existing_signatures
                ):
                    skipped_count += 1
                    continue
                md = r["metadata"]
                record = {
                    "id": r["id"],
                    "collection_id": collection.uuid,
                    "embedding": r["embedding"],
                    "document": r["text"],
                    "cmetadata": md,
                    key_field: r["key"],
                }
                record.update({column: md.get(column) for column in self._PROMOTED_COLUMNS})
                if write_lineage:
                    record[lineage_column] = r["document_id"]
                data.append(record)

            if skipped_count > 0:
                logger.info(
                    "Skipping %d existing chunks based on (%s, chunk_hash).",
                    skipped_count, key_field,
                )

            if data:
                stmt = insert(self.EmbeddingStore).values(data)
                refreshed = ["embedding", "document", "cmetadata", key_field, *self._PROMOTED_COLUMNS]
                set_ = {column: getattr(stmt.excluded, column) for column in refreshed}
                if write_lineage:
                    set_[lineage_column] = func.coalesce(
                        getattr(stmt.excluded, lineage_column),
                        getattr(self.EmbeddingStore, lineage_column),
                    )
                on_conflict_stmt = stmt.on_conflict_do_update(
                    index_elements=["id"], set_=set_,
                )
                session.execute(on_conflict_stmt)

            session.commit()

        return ids_

    def _has_lineage_column(self, session: Session) -> bool:
        """Return whether ``_LINEAGE_COLUMN`` exists on the store's table.

        Probed once per store instance, before anything is written in
        ``session``. A failed probe rolls the session back, counts as absent
        and logs the exception in one warning per process; a genuinely absent
        column logs a separate one-time "missing" warning.

        Args:
            session: Open session used for the probe.

        Returns:
            True once ``migrate_document_lineage.sql`` has been applied.
        """
        cached = getattr(self, "_lineage_column_present", None)
        if cached is not None:
            return cached
        table = self.EmbeddingStore.__tablename__
        try:
            present = column_exists(session, table, self._LINEAGE_COLUMN)
        except Exception as exc:
            # Nothing is written yet; clear an aborted transaction so the
            # insert can still run.
            session.rollback()
            warn_once(
                logger, f"{table}.{self._LINEAGE_COLUMN}.probe",
                "%s.%s lineage probe failed, writing NULL: %s",
                table, self._LINEAGE_COLUMN, exc,
            )
            self._lineage_column_present = False
            return False
        if not present:
            warn_once(
                logger, f"{table}.{self._LINEAGE_COLUMN}",
                "Column %s.%s is missing; chunks are written without lineage. "
                "Apply %s.", table, self._LINEAGE_COLUMN, _LINEAGE_MIGRATION,
            )
        self._lineage_column_present = present
        return present


class CelexPGVectorPgQwen(CelexPGVector):
    """
    ``CelexPGVector`` backed by the ``pg_embedding_qwen`` table.

    Use this store for Qwen3/Ollama embeddings.  The ``pg_embedding_qwen``
    table has no FK to ``langchain_pg_collection``, but the ``collection_id``
    column is retained for schema compatibility.
    """

    _EMBEDDING_STORE = PgEmbeddingQwenStore
    _LINEAGE_COLUMN = "document_id"


class CelexPGVectorPgBookQwen3(CelexPGVector):
    """
    ``CelexPGVector`` backed by the ``pg_embedding_book_qwen`` table.

    Use this store for book-section embeddings produced by
    ``BookMarkdownIngestor``.  Deduplication is keyed on ``(book_name,
    chunk_hash)`` instead of ``(celex_id, chunk_hash)``.
    """

    _EMBEDDING_STORE = PgEmbeddingBookQwen3Store
    _DEDUP_KEY_FIELD = "book_name"
    _PROMOTED_COLUMNS = (
        "doc_type", "token_count", "path", "level", "title", "text_line",
        "source", "chunk_hash", "doc_pos",
    )
