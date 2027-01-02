"""Markdown header splitter and recursive character splitter.

Ported from ``langchain-text-splitters`` 1.1.2 and limited to the options this
project uses. The chunk boundaries of the stored corpus depend on details such
as the ``"  \\n"`` join and the dropped non-printable characters, so change
behaviour here only together with a re-chunk of the corpus.

The ported code is under the MIT License:

Copyright (c) LangChain, Inc.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
"""

import logging
import re
from typing import Callable, Literal

from pipelines.utils.rag_types import Document

logger = logging.getLogger(__name__)

#: Paragraph, line, space, character.
DEFAULT_SEPARATORS: list[str] = ["\n\n", "\n", " ", ""]

_SECTION_JOIN = "  \n"
_BACKTICK_FENCE = "```"
_TILDE_FENCE = "~~~"


def split_markdown_headers(text: str, headers: list[tuple[str, str]]) -> list[Document]:
    """Split Markdown into one document per header section, headers included.

    Args:
        text: Markdown text.
        headers: (markdown prefix, metadata key) pairs, e.g. ``("#", "Header 1")``.

    Returns:
        Sections in order; ``metadata`` holds the headers above each section.
    """
    by_length = sorted(headers, key=lambda header: len(header[0]), reverse=True)
    blocks: list[Document] = []
    content: list[str] = []
    # Metadata of the lines in `content`; lags `active` by one line so that a
    # header line closes the previous block under the previous metadata.
    content_metadata: dict[str, str] = {}
    active: dict[str, str] = {}
    stack: list[tuple[int, str]] = []
    fence = ""

    def close_block() -> None:
        if content:
            blocks.append(Document(
                page_content="\n".join(content), metadata=content_metadata.copy()))
            content.clear()

    for raw_line in text.split("\n"):
        line = "".join(filter(str.isprintable, raw_line.strip()))
        if fence:
            if line.startswith(fence):
                fence = ""
        elif line.startswith(_BACKTICK_FENCE) and line.count(_BACKTICK_FENCE) == 1:
            fence = _BACKTICK_FENCE
        elif line.startswith(_TILDE_FENCE):
            fence = _TILDE_FENCE
        if fence:
            content.append(line)
            continue

        header = next(
            ((prefix, name) for prefix, name in by_length if _is_header(line, prefix)), None)
        if header is not None:
            prefix, name = header
            level = prefix.count("#")
            while stack and stack[-1][0] >= level:
                active.pop(stack.pop()[1], None)
            stack.append((level, name))
            active[name] = line[len(prefix):].strip()
            close_block()
            content.append(line)
        elif line:
            content.append(line)
        else:
            close_block()
        content_metadata = active.copy()

    close_block()
    return _merge_blocks(blocks)


def _is_header(line: str, prefix: str) -> bool:
    """Return whether ``line`` is a header with exactly this prefix."""
    return line.startswith(prefix) and (len(line) == len(prefix) or line[len(prefix)] == " ")


def _merge_blocks(blocks: list[Document]) -> list[Document]:
    """Join neighbouring blocks of one section, and a bare header with a deeper one."""
    merged: list[Document] = []
    for block in blocks:
        last = merged[-1] if merged else None
        if last is not None and last.metadata == block.metadata:
            last.page_content += _SECTION_JOIN + block.page_content
        elif (
            last is not None
            and len(last.metadata) < len(block.metadata)
            and last.page_content.split("\n")[-1].startswith("#")
        ):
            last.page_content += _SECTION_JOIN + block.page_content
            last.metadata = block.metadata
        else:
            merged.append(block)
    return merged


class RecursiveSplitter:
    """Split text at the first separator that occurs, going finer where needed."""

    def __init__(
        self,
        chunk_size: int,
        length: Callable[[str], int],
        separators: list[str] | None = None,
        keep_separator: Literal["start", "end"] = "start",
    ) -> None:
        """Build the splitter.

        Args:
            chunk_size: Maximum chunk size in units of ``length``.
            length: Measures a text, e.g. in tokens.
            separators: Literal separators, coarsest first; None uses
                ``DEFAULT_SEPARATORS``. An empty string splits characters.
            keep_separator: Side of a cut on which the separator stays.

        Raises:
            ValueError: If ``chunk_size`` is not positive.
        """
        if chunk_size <= 0:
            raise ValueError(f"chunk_size must be > 0, got {chunk_size}")
        self.chunk_size = chunk_size
        self.length = length
        self.separators = separators or DEFAULT_SEPARATORS
        self.keep_separator = keep_separator

    def split_text(self, text: str) -> list[str]:
        """Split a text into chunks without overlap.

        Args:
            text: Text to split.

        Returns:
            Chunks in order, stripped of surrounding whitespace. A chunk can
            exceed the limit only if no separator splits it further.
        """
        return self._split(text, self.separators)

    def _split(self, text: str, separators: list[str]) -> list[str]:
        """Split with the first separator found in ``text``, recursing with finer ones."""
        separator, finer = separators[-1], []
        for index, candidate in enumerate(separators):
            if not candidate or candidate in text:
                separator = candidate
                finer = separators[index + 1:] if candidate else []
                break

        chunks: list[str] = []
        small: list[str] = []
        for piece in self._cut(text, separator):
            if self.length(piece) < self.chunk_size:
                small.append(piece)
                continue
            chunks.extend(self._merge(small))
            small = []
            chunks.extend(self._split(piece, finer) if finer else [piece])
        chunks.extend(self._merge(small))
        return chunks

    def _cut(self, text: str, separator: str) -> list[str]:
        """Cut at every separator, leaving it attached to one side."""
        if not separator:
            return list(text)
        first, *rest = re.split(f"({re.escape(separator)})", text)
        if self.keep_separator == "start":
            pieces = [first, *(sep + body for sep, body in zip(rest[::2], rest[1::2]))]
        else:
            bodies, seps = [first, *rest[1::2]], [*rest[::2], ""]
            pieces = [body + sep for body, sep in zip(bodies, seps)]
        return [piece for piece in pieces if piece]

    def _merge(self, pieces: list[str]) -> list[str]:
        """Pack consecutive pieces into chunks of at most ``chunk_size``."""
        chunks: list[str] = []
        current: list[str] = []
        total = 0
        for piece in pieces:
            size = self.length(piece)
            if total + size > self.chunk_size:
                if total > self.chunk_size:
                    logger.warning(
                        "Created a chunk of size %d, which is longer than the specified %d",
                        total, self.chunk_size)
                chunks.append("".join(current).strip())
                current, total = [], 0
            current.append(piece)
            total += size
        chunks.append("".join(current).strip())
        return [chunk for chunk in chunks if chunk]
