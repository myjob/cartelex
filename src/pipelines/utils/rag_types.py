"""Shared types of the chunking and embedding code."""

from typing import Any, Protocol

from pydantic import BaseModel, Field


class Document(BaseModel):
    """A piece of text with its metadata, before or after embedding."""

    id: str | None = Field(default=None, description="Row id; None lets the store generate one.")
    page_content: str = Field(description="Text of the chunk.")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Header path, token count and source fields.")


class Embeddings(Protocol):
    """Anything that turns text into vectors."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed texts for storage.

        Args:
            texts: Texts to embed.

        Returns:
            One vector per text, in order.
        """
        ...

    def embed_query(self, text: str) -> list[float]:
        """Embed one search query.

        Args:
            text: Query text.

        Returns:
            The query vector.
        """
        ...
