"""Unit tests for the scope-empty fallback in RegexRetriever (#366).

``law_article_operative`` reads Article citations from the ``operative``
section via a regex. For a decision without any ``operative`` chunk (a section
classifier miss) the scoped regex returned ``[]``. The retriever now repeats
the search unscoped when the document has no chunk of the scoped types; a
section that exists but carries no citation stays empty.
"""

import unittest
from unittest.mock import MagicMock

from extract.rag.regex_retriever import RegexRetriever

CELEX = "39523_5272_13"
REGEX = r"(Article \d+)"
SCOPE = ["operative"]
HIT = [{"law_article": "Article 102"}]


def _repo(section_chunk_count: int) -> MagicMock:
    """A repo whose regex search hits only when unscoped.

    Args:
        section_chunk_count: What ``count_section_chunks`` reports.

    Returns:
        The mocked repository.
    """
    repo = MagicMock()
    repo.count_section_chunks.return_value = section_chunk_count
    repo.regex_retriever.side_effect = (
        lambda celex_id, regex, section_types=None: [] if section_types else HIT
    )
    return repo


class TestRegexScopeFallback(unittest.TestCase):
    """A missing section widens the regex search; an empty one does not."""

    def test_missing_section_falls_back_unscoped(self):
        """No chunk of the scoped types: the unscoped matches are returned."""
        repo = _repo(section_chunk_count=0)

        result = RegexRetriever(repo).regex_retriever(CELEX, REGEX, section_types=SCOPE)

        self.assertEqual(result, HIT)
        scopes = [c.kwargs["section_types"] for c in repo.regex_retriever.call_args_list]
        self.assertEqual(scopes, [None])

    def test_present_section_without_hits_stays_empty(self):
        """The section exists but cites no article: a real empty answer."""
        repo = _repo(section_chunk_count=3)

        result = RegexRetriever(repo).regex_retriever(CELEX, REGEX, section_types=SCOPE)

        self.assertEqual(result, [])
        self.assertEqual(repo.regex_retriever.call_count, 1)

    def test_unscoped_call_skips_count(self):
        """Without a scope there is nothing to check."""
        repo = _repo(section_chunk_count=0)

        RegexRetriever(repo).regex_retriever(CELEX, REGEX)

        repo.count_section_chunks.assert_not_called()

    def test_fallback_logs_warning(self):
        """The fallback is logged with the celex_id."""
        repo = _repo(section_chunk_count=0)

        with self.assertLogs("extract.rag.regex_retriever", "WARNING") as logs:
            RegexRetriever(repo).regex_retriever(CELEX, REGEX, section_types=SCOPE)

        self.assertTrue(any(CELEX in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
