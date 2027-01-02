"""Unit tests for the splitters ported from LangChain.

The expected values were recorded from ``langchain-text-splitters`` 1.1.2, so
they pin the chunk boundaries of the stored corpus.

Run with:
    PYTHONPATH=src .venv/bin/python -m unittest pipelines.utils.tests.test_text_splitters
"""

import unittest

from config.settings import settings
from pipelines.utils.text_splitters import RecursiveSplitter, split_markdown_headers

HEADERS = [("#", "Header 1"), ("##", "Header 2")]
FENCE = "`" * 3
SENTENCES = [f"Sentence {n} is here." for n in range(40)]


def _split(text: str) -> list[tuple[str, dict[str, str]]]:
    """Return ``(content, metadata)`` per section of ``text``."""
    return [(d.page_content, d.metadata) for d in split_markdown_headers(text, HEADERS)]


class SplitMarkdownHeadersTests(unittest.TestCase):
    """Sections, their metadata and their whitespace."""

    def test_headers_are_kept_and_nested_in_metadata(self) -> None:
        """A header stays in the content and a deeper one adds a key."""
        self.assertEqual(
            _split("# A\n\ntext\n\n## B\nmore\n\n# C\nend"),
            [
                ("# A  \ntext", {"Header 1": "A"}),
                ("## B\nmore", {"Header 1": "A", "Header 2": "B"}),
                ("# C\nend", {"Header 1": "C"}),
            ],
        )

    def test_lines_in_a_section_join_with_two_spaces_and_newline(self) -> None:
        """Blank lines become a Markdown hard break."""
        self.assertEqual(
            _split("# A\n\none\n\ntwo"), [("# A  \none  \ntwo", {"Header 1": "A"})])

    def test_header_inside_code_fence_is_text(self) -> None:
        """Both fence styles hide a ``#`` line."""
        for fence in (FENCE, "~~~"):
            with self.subTest(fence=fence):
                self.assertEqual(
                    _split(f"# A\n{fence}\n# no\n{fence}\n# B\nx"),
                    [
                        (f"# A\n{fence}\n# no\n{fence}", {"Header 1": "A"}),
                        ("# B\nx", {"Header 1": "B"}),
                    ],
                )

    def test_non_printable_characters_are_dropped(self) -> None:
        """Zero-width and no-break spaces disappear."""
        self.assertEqual(
            _split("# A\n\nx\u200by\u00a0z"), [("# A  \nxyz", {"Header 1": "A"})])

    def test_header_directly_above_deeper_header_is_merged(self) -> None:
        """A header without text joins the deeper section below it."""
        self.assertEqual(
            _split("# A\n\n## B\ntext"),
            [("# A  \n## B\ntext", {"Header 1": "A", "Header 2": "B"})],
        )


class RecursiveSplitterTests(unittest.TestCase):
    """Chunk boundaries of the recursive fallback."""

    def test_recursive_default_separators(self) -> None:
        """Without line breaks the default splits at spaces."""
        chunks = RecursiveSplitter(chunk_size=120, length=len).split_text(" ".join(SENTENCES))
        self.assertEqual(len(chunks), 7)
        self.assertEqual(chunks[0], " ".join(SENTENCES[:6]))
        self.assertEqual(
            chunks[1],
            "Sentence 6 is here. Sentence 7 is here. Sentence 8 is here. "
            "Sentence 9 is here. Sentence 10 is here. Sentence 11 is",
        )
        self.assertEqual(
            chunks[6],
            "34 is here. Sentence 35 is here. Sentence 36 is here. "
            "Sentence 37 is here. Sentence 38 is here. Sentence 39 is here.",
        )

    def test_recursive_keep_separator_end(self) -> None:
        """Sentence separators stay at the end of a chunk."""
        chunks = RecursiveSplitter(
            chunk_size=120, length=len,
            separators=settings.TRANSLATE_SPLIT_SEPARATORS, keep_separator="end",
        ).split_text(" ".join(SENTENCES))
        bounds = [0, 6, 11, 16, 21, 26, 31, 36, 40]
        self.assertEqual(
            chunks, [" ".join(SENTENCES[a:b]) for a, b in zip(bounds, bounds[1:])])

    def test_recursive_splits_a_word_longer_than_the_chunk(self) -> None:
        """The last separator cuts between characters."""
        self.assertEqual(
            RecursiveSplitter(chunk_size=10, length=len).split_text("x" * 25),
            ["x" * 10, "x" * 10, "x" * 5],
        )

    def test_chunk_size_must_be_positive(self) -> None:
        """A zero chunk size is refused."""
        with self.assertRaises(ValueError):
            RecursiveSplitter(chunk_size=0, length=len)


if __name__ == "__main__":
    unittest.main()
