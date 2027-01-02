"""Unit tests for the separators and table handling of TokenTargetMarkdownSplitter.

Run with:
    PYTHONPATH=src .venv/bin/python -m unittest pipelines.utils.tests.test_token_target_markdown_splitter
"""

import unittest

from config.settings import settings
from pipelines.utils.TokenSizeTargetMarkdownSplitter import TokenTargetMarkdownSplitter
from pipelines.utils.rag_types import Document
from pipelines.utils.text_splitters import DEFAULT_SEPARATORS

HEADERS = [("#", "Header 1"), ("##", "Header 2")]
SENTENCES = [
    f"Die Kommission stellt in Randnummer {n} fest, dass die Vereinbarung den Wettbewerb beschraenkt."
    for n in range(40)
]


class SeparatorTests(unittest.TestCase):
    """Fallback splitting of a single oversized block."""

    def test_oversized_paragraph_splits_at_sentence_end(self) -> None:
        """No sentence is cut when a paragraph exceeds the chunk size."""
        text = "# Entscheidung\n\n" + " ".join(SENTENCES)
        splitter = TokenTargetMarkdownSplitter(
            HEADERS, chunk_size=60, separators=settings.TRANSLATE_SPLIT_SEPARATORS)
        chunks = [d.page_content for d in splitter.split_text(text)]
        self.assertGreater(len(chunks), 3)
        for chunk in (c for c in chunks if not c.startswith("#")):
            self.assertTrue(chunk.rstrip().endswith("."), chunk[-60:])
        joined = "\n".join(chunks)
        for sentence in SENTENCES:
            self.assertIn(sentence, joined)

    def test_default_separators_unchanged(self) -> None:
        """Without separators the ingestion behaviour uses the default separators."""
        splitter = TokenTargetMarkdownSplitter(HEADERS, chunk_size=60)
        self.assertEqual(splitter.recursive_splitter.separators, DEFAULT_SEPARATORS)


HTML_HEADER = "<tr><td>Company</td><td>Fine</td></tr>"
PIPE_HEADER = "| Company | Fine |\n|---|---|"


def _html_table(rows: int) -> str:
    """Return a one-line HTML table, as MinerU writes it."""
    body = "".join(f"<tr><td>Firm {n}</td><td>{n} EUR</td></tr>" for n in range(rows))
    return f"<table>{HTML_HEADER}{body}</table>"


def _pipe_table(rows: int) -> str:
    """Return a pipe table."""
    return "\n".join([PIPE_HEADER, *(f"| Firm {n} | {n} EUR |" for n in range(rows))])


def _chunks(text: str, chunk_size: int = 200, **kwargs: bool) -> list[Document]:
    """Split ``text`` with the ingestion headers."""
    return TokenTargetMarkdownSplitter(HEADERS, chunk_size=chunk_size, **kwargs).split_text(text)


class TableTests(unittest.TestCase):
    """Tables in a section above the chunk size."""

    LONG = " ".join(SENTENCES[:8])

    def test_small_table_in_long_section_stays_whole(self) -> None:
        """A table that fits is inside exactly one chunk, wherever it sits."""
        for table in (_html_table(6), _pipe_table(6)):
            for lead in range(1, 9):
                with self.subTest(table=table[:8], lead=lead):
                    text = f"# A\n\n{' '.join(SENTENCES[:lead])}\n\n{table}\n\n{self.LONG}"
                    contents = [d.page_content.replace("  \n", "\n") for d in _chunks(text)]
                    self.assertEqual(sum(table in c for c in contents), 1)

    def test_caption_stays_with_table(self) -> None:
        """A short caption is in the same chunk as its table."""
        text = f"# A\n\nTable 1: fines\n\n{_html_table(6)}\n\n{self.LONG}\n\n{self.LONG}"
        holder = next(d.page_content for d in _chunks(text) if "<table>" in d.page_content)
        self.assertIn("Table 1: fines", holder)

    def test_large_table_repeats_header(self) -> None:
        """No data row is without its column names."""
        for table, header in ((_html_table(40), HTML_HEADER), (_pipe_table(60), "| Company | Fine |")):
            with self.subTest(header=header):
                docs = _chunks(f"# A\n\n{table}")
                holders = [d for d in docs if "Firm" in d.page_content]
                self.assertGreater(len(holders), 1)
                for doc in holders:
                    self.assertIn(header, doc.page_content)
                for doc in docs:
                    self.assertLessEqual(doc.metadata["token_count"], 200)

    def test_short_heading_stays_with_large_table(self) -> None:
        """The title and unit of a large table are in the chunk of its first rows."""
        for table in (_html_table(40), _pipe_table(60)):
            with self.subTest(table=table[:8]):
                docs = _chunks(f"# Annex IV\n\nFines in million EUR\n\n{table}")
                self.assertIn("Fines in million EUR", docs[0].page_content)
                self.assertIn("Firm 0", docs[0].page_content)
                for doc in docs:
                    self.assertLessEqual(doc.metadata["token_count"], 200)

    def test_cut_table_is_noticed_beside_a_longer_one(self) -> None:
        """A table equal to the start of another one is still kept whole."""
        longer, shorter = _pipe_table(16), _pipe_table(13)
        for words in range(40, 120, 5):
            with self.subTest(words=words):
                text = f"# A\n\n{longer}\n\n{'word ' * words}\n\n{shorter}\n\n{self.LONG}"
                contents = [d.page_content.replace("  \n", "\n") for d in _chunks(text)]
                self.assertEqual(sum(c.count(shorter) for c in contents), 2)

    def test_repeat_can_be_disabled(self) -> None:
        """Translation must not get the header row twice."""
        contents = [d.page_content for d in _chunks(
            f"# A\n\n{_html_table(40)}", repeat_table_header=False)]
        self.assertGreater(len(contents), 1)
        self.assertEqual(sum(c.count(HTML_HEADER) for c in contents), 1)
        self.assertEqual("".join("".join(contents).split()),
                         "".join(f"# A{_html_table(40)}".split()))

    def test_identical_tables_are_both_kept(self) -> None:
        """A repeated table is no duplicate to drop."""
        table = _html_table(6)
        contents = [d.page_content for d in _chunks(
            f"# A\n\n{table}\n\n{self.LONG}\n\n{table}\n\n{self.LONG}")]
        self.assertEqual(sum(c.count(table) for c in contents), 2)

    def test_block_without_cut_table_is_unchanged(self) -> None:
        """The table rules leave every other block alone."""
        splitter = TokenTargetMarkdownSplitter(HEADERS, chunk_size=200)
        block = f"# A  \n{_html_table(2)}  \n{self.LONG}  \n{self.LONG}"
        expected = splitter.recursive_splitter.split_text(block)
        self.assertTrue(any(_html_table(2) in chunk for chunk in expected))
        self.assertEqual([d.page_content for d in splitter._split_block(block, {})], expected)

    def test_token_count_matches_content(self) -> None:
        """The stored count is that of the final chunk text."""
        splitter = TokenTargetMarkdownSplitter(HEADERS, chunk_size=200)
        for doc in splitter.split_text(f"# A\n\n{self.LONG}\n\n{_html_table(40)}"):
            self.assertEqual(doc.metadata["token_count"], splitter._token_len(doc.page_content))

    def test_oversized_row_is_still_split(self) -> None:
        """A single row above the limit is the one case that is cut inside."""
        row = f"<tr><td>{' '.join(SENTENCES)}</td></tr>"
        docs = _chunks(f"# A\n\n<table>{HTML_HEADER}{row}</table>")
        self.assertGreater(len(docs), 2)
        for doc in docs:
            self.assertLessEqual(doc.metadata["token_count"], 200)


class HeadingBoundaryTests(unittest.TestCase):
    """The switch for starting a chunk at every heading."""

    TEXT = "\n\n".join(f"# Part {n}\n\n{' '.join(SENTENCES[:3])}" for n in range(4))

    def test_heading_starts_a_chunk_by_default(self) -> None:
        """Every section above the size of a bare heading is its own chunk."""
        self.assertEqual(len(_chunks(self.TEXT, 500)), 4)

    def test_short_sections_are_packed_when_off(self) -> None:
        """Sections are joined up to the chunk size; the first one names the chunk."""
        docs = _chunks(self.TEXT, 500, split_at_headings=False)
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0].metadata["Header 1"], "Part 0")
        for n in range(4):
            self.assertIn(f"# Part {n}", docs[0].page_content)


class PageStampTests(unittest.TestCase):
    """Page stamps that the PDF conversion wrote as headings."""

    STAMPS = "# RESTREINT UE\n\n# UNTIL ADOPTION"

    def _stamped(self, pages: int) -> str:
        """Return one article per page, each page cut in its middle by the stamps."""
        return "\n\n".join(
            f"# Article {n}\n\n{' '.join(SENTENCES[:4])}\n\n{self.STAMPS}\n\nFine of firm {n}"
            for n in range(pages))

    def test_stamp_does_not_cut_a_section(self) -> None:
        """The text below a stamp stays in the chunk and section above it."""
        docs = _chunks(self._stamped(12))
        for n in range(12):
            holder = next(d for d in docs if f"Fine of firm {n}" in d.page_content.split("  \n"))
            self.assertIn(f"# Article {n}", holder.page_content.split("  \n"))
        self.assertEqual({d.metadata["Header 1"] for d in docs},
                         {f"Article {n}" for n in range(12)})

    def test_stamp_is_kept_as_plain_text(self) -> None:
        """No text is lost, but later steps do not see a heading."""
        joined = "\n".join(d.page_content for d in _chunks(self._stamped(12)))
        self.assertEqual(joined.count("RESTREINT UE"), 12)
        self.assertNotIn("# RESTREINT UE", joined)

    def test_stamp_before_subheading_keeps_the_section_boundary(self) -> None:
        """A stamp at the page end does not pull the section into the next one."""
        text = "\n\n".join(
            f"# Part {n}\n\n{' '.join(SENTENCES[:4])}\n\n# DRAFT\n\n## Sub {n}\n\n{' '.join(SENTENCES[:4])}"
            for n in range(12))
        first = _chunks(text)[0]
        self.assertNotIn("Header 2", first.metadata)
        self.assertNotIn("## Sub 0", first.page_content)

    def test_heading_repeated_in_one_part_still_splits(self) -> None:
        """Form headings of an annex are real headings, however often they occur."""
        annex = "\n\n".join(f"# Main Assets\n\n{SENTENCES[n]} {SENTENCES[n]}" for n in range(20))
        body = "\n\n".join(f"# Part {n}\n\n{self._long()}" for n in range(8))
        docs = _chunks(f"{body}\n\n{annex}")
        holders = [d for d in docs if "# Main Assets" in d.page_content]
        self.assertEqual(sum(d.page_content.count("# Main Assets") for d in holders), 20)
        self.assertEqual({d.metadata["Header 1"] for d in holders}, {"Main Assets"})

    def test_rare_heading_across_the_document_still_splits(self) -> None:
        """A few repeats from start to end are no stamp."""
        docs = _chunks("\n\n".join(f"# Conclusion\n\n{self._long()}" for _ in range(9)))
        self.assertTrue(all(d.metadata["Header 1"] == "Conclusion" for d in docs))

    @staticmethod
    def _long() -> str:
        """Return text well above the size of a bare heading."""
        return " ".join(SENTENCES[:6])


if __name__ == "__main__":
    unittest.main()
