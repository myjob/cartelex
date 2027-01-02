import re
from collections import defaultdict
from typing import List

import tiktoken

from pipelines.utils.markdown_tables import Segment, segment_tables, split_table
from pipelines.utils.rag_types import Document
from pipelines.utils.text_splitters import RecursiveSplitter, split_markdown_headers

# A buffer below this is likely just a header and must not become a chunk.
_SMALL_BUFFER_TOKENS = 50
_PIECE_JOIN = "\n\n"
# A heading is a page stamp if it occurs at least this often ...
_STAMP_MIN_COUNT = 10
# ... and its first and last occurrence are this share of the lines apart.
# Real headings repeat within one part, e.g. the forms of an annex.
_STAMP_MIN_SPREAD = 0.8
_HEADING_LINE = re.compile(r"#{1,6}\s+(\S.*)")


def demote_page_stamps(text: str) -> str:
    """Turn page stamps written as headings into plain text.

    The PDF conversion writes stamps such as ``RESTREINT UE`` or ``DRAFT`` as a
    heading on every page, where they would cut a section in the middle.

    Args:
        text: Markdown text.

    Returns:
        The text with the ``#`` marks of the stamps removed; nothing else changes.
    """
    lines = text.split("\n")
    places: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for number, line in enumerate(lines):
        match = _HEADING_LINE.fullmatch(line.strip())
        if match:
            places[" ".join(match[1].split()).casefold()].append((number, match[1]))
    for found in places.values():
        spread = (found[-1][0] - found[0][0]) / len(lines)
        if len(found) >= _STAMP_MIN_COUNT and spread >= _STAMP_MIN_SPREAD:
            for number, title in found:
                lines[number] = title
    return "\n".join(lines)


class TokenTargetMarkdownSplitter:
    def __init__(
        self,
        headers_to_split_on: List[tuple],
        chunk_size: int = 500,
        model_name: str = "gpt-3.5-turbo",
        separators: list[str] | None = None,
        repeat_table_header: bool = True,
        split_at_headings: bool = True,
    ) -> None:
        """Build the splitter.

        Args:
            headers_to_split_on: (markdown prefix, metadata key) pairs.
            chunk_size: Target chunk size in tiktoken tokens.
            model_name: tiktoken model whose encoding measures tokens.
            separators: Separators of the recursive fallback for a block above
                the chunk size, tried in order; kept at the end of a chunk.
                None keeps the default (paragraph, line, space, char).
            repeat_table_header: Start every part of a cut table with its header
                row. Use False if the chunks are joined into one text again.
            split_at_headings: Start a new chunk at every heading once the
                current one is more than a bare heading. Use False to pack short
                sections together up to the chunk size.
        """
        self.chunk_size = chunk_size
        self.repeat_table_header = repeat_table_header
        self.split_at_headings = split_at_headings
        self.tokenizer = tiktoken.encoding_for_model(model_name)

        self.headers_to_split_on = headers_to_split_on

        # Recursive splitter for breaking down merged blocks that exceed limit
        self.recursive_splitter = RecursiveSplitter(
            chunk_size=chunk_size,
            length=self._token_len,
            separators=separators,
            keep_separator="start" if separators is None else "end",
        )

    def _token_len(self, text: str) -> int:
        return len(self.tokenizer.encode(text))

    def split_text(self, text: str) -> List[Document]:
        raw_splits = split_markdown_headers(
            demote_page_stamps(text), self.headers_to_split_on)

        final_docs = []
        current_content_parts = []
        current_token_count = 0
        current_metadata = {}

        for split in raw_splits:
            if not current_content_parts:
                current_metadata = split.metadata.copy()

            content = split.page_content
            token_count = self._token_len(content)

            # --- HEADER BOUNDARY LOGIC ---
            headers_changed = self.split_at_headings and current_metadata != split.metadata
            buffer_is_small = current_token_count < _SMALL_BUFFER_TOKENS

            if headers_changed and current_content_parts:
                if buffer_is_small:
                    # Orphaned header merge: adopt the new section's metadata
                    current_metadata = split.metadata.copy()
                else:
                    # Flush large section before starting new header
                    self._flush_buffer(
                        final_docs, current_content_parts, current_metadata
                    )
                    current_content_parts = []
                    current_metadata = split.metadata.copy()
                    current_token_count = 0

            # Calculate hypothetical size if we merge
            combined_size = current_token_count + token_count

            # --- CASE 1: Fits in Buffer ---
            if combined_size <= self.chunk_size:
                current_content_parts.append(content)
                current_token_count += token_count
                continue

            # --- CASE 2: Overflow Detected ---
            # We must decide: Flush buffer? Or Merge & Recursively Split?

            # Heuristic: If current buffer is small (< 50 tokens), it's likely just a Header.
            # We SHOULD NOT orphan it. We must force merge.
            buffer_is_small_header = current_token_count < _SMALL_BUFFER_TOKENS

            if buffer_is_small_header and current_content_parts:
                # MERGE STRATEGY: Combine Buffer + New Content -> Recursive Split
                # This keeps the header attached to the new content
                combined_content = "\n\n".join(current_content_parts + [content])

                # Split the Combined Block
                final_docs.extend(self._split_block(combined_content, current_metadata))

                # Reset Buffer
                current_content_parts = []
                current_token_count = 0
                current_metadata = {}

            else:
                # FLUSH STRATEGY: Buffer is a full chunk already. Flush it.
                if current_content_parts:
                    self._flush_buffer(
                        final_docs, current_content_parts, current_metadata
                    )

                # Now handle the new content
                # If the new content ITSELF is huge, split it recursively
                if token_count > self.chunk_size:
                    final_docs.extend(self._split_block(content, split.metadata))

                    # Reset
                    current_content_parts = []
                    current_token_count = 0
                    current_metadata = {}
                else:
                    # Otherwise start new buffer with this content
                    current_content_parts = [content]
                    current_token_count = token_count
                    current_metadata = split.metadata.copy()

        # Final Flush
        if current_content_parts:
            self._flush_buffer(final_docs, current_content_parts, current_metadata)

        return final_docs

    def _split_block(self, text: str, metadata: dict[str, str]) -> List[Document]:
        """Split one block above the chunk size.

        Args:
            text: Content of the block.
            metadata: Header metadata, copied onto every chunk.

        Returns:
            Chunks in order, each with its ``token_count``.
        """
        return [
            Document(
                page_content=chunk,
                metadata={**metadata, "token_count": self._token_len(chunk)},
            )
            for chunk in self._split_around_tables(text)
        ]

    def _split_around_tables(self, text: str) -> list[str]:
        """Split text so that tables stay whole or are cut between rows.

        Args:
            text: Content of a block above the chunk size.

        Returns:
            Chunks in order. Without a cut table they are those of the
            recursive splitter.
        """
        chunks = self.recursive_splitter.split_text(text)
        segments = segment_tables(text)
        tables = {s.text.strip() for s in segments if s.is_table}
        # Counted in the text, not in the segments: a table can also be the
        # beginning of a longer one.
        if all(sum(c.count(t) for c in chunks) >= text.count(t) for t in tables):
            return chunks

        packed: list[str] = []
        for segment in segments:
            last = packed[-1] if packed else ""
            lead = last + _PIECE_JOIN if 0 < self._token_len(last) < _SMALL_BUFFER_TOKENS else ""
            for index, piece in enumerate(self._split_segment(segment, lead)):
                # Pieces of one segment were cut apart on purpose.
                joined = f"{packed[-1]}{_PIECE_JOIN}{piece}" if packed and index == 0 else None
                if joined is not None and self._token_len(joined) <= self.chunk_size:
                    packed[-1] = joined
                else:
                    packed.append(piece)
        return packed

    def _split_segment(self, segment: Segment, lead: str) -> list[str]:
        """Split a table between rows, leaving room for ``lead``, and other text recursively."""
        text = segment.text.strip()
        if not segment.is_table:
            return self.recursive_splitter.split_text(text)
        if self._token_len(text) <= self.chunk_size:
            return [text]
        pieces: list[str] = []
        for part in split_table(
            text, self.chunk_size, self._token_len, self.repeat_table_header, lead
        ):
            if self._token_len(part) <= self.chunk_size:
                pieces.append(part.strip())
            else:  # a single row above the chunk size
                pieces.extend(self.recursive_splitter.split_text(part))
        return pieces

    def _flush_buffer(self, final_docs_list, content_parts, metadata):
        if not content_parts:
            return
        full_content = "\n\n".join(content_parts)
        metadata["token_count"] = self._token_len(full_content)
        final_docs_list.append(Document(page_content=full_content, metadata=metadata))
