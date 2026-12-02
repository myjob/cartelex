"""Tests for the tolerant ExtractionResult envelope and date_range row mapping."""

import unittest
from unittest.mock import MagicMock

from pipelines.agent_dspy.dspy_signature import ExtractionResult, join_start_end_pair
from pipelines.agent_dspy.fact_extractor_param import FactExtractorParamVO
from pipelines.agent_dspy.universal_modules import FactContextModule


class TestExtractionResultEnvelope(unittest.TestCase):
    """ExtractionResult accepts the envelope-less shapes the LLM emits."""

    def test_bare_dict_is_wrapped(self) -> None:
        """The 38344_5856_3 answer (row without envelope) validates as one row."""
        result = ExtractionResult.model_validate({"start_date": "2002-09-17", "end_date": "2010-06-30"})
        self.assertEqual(result.extracted_facts, [{"start_date": "2002-09-17", "end_date": "2010-06-30"}])

    def test_bare_list_is_wrapped(self) -> None:
        """A bare JSON array becomes the row list."""
        result = ExtractionResult.model_validate([{"company": "A"}, {"company": "B"}])
        self.assertEqual(len(result.extracted_facts), 2)

    def test_enveloped_answer_unchanged(self) -> None:
        """A compliant answer is not rewritten."""
        result = ExtractionResult.model_validate({"extracted_facts": [{"date_range": "2002 : 2010"}]})
        self.assertEqual(result.extracted_facts, [{"date_range": "2002 : 2010"}])


class TestJoinStartEndPair(unittest.TestCase):
    """join_start_end_pair joins bounds only when date_range is absent."""

    def test_joins_flat_pair(self) -> None:
        """start_date/end_date become 'START : END'."""
        joined = join_start_end_pair({"start_date": "2002-09", "end_date": "2010-06-30"})
        self.assertEqual(joined["date_range"], "2002-09 : 2010-06-30")

    def test_keeps_existing_date_range(self) -> None:
        """An existing date_range wins over stray bounds."""
        row = {"date_range": "1999 : 2001", "start": "1990", "end": "1991"}
        self.assertIs(join_start_end_pair(row), row)


class TestFactContextDateRangeRows(unittest.TestCase):
    """FactContextModule maps start/end rows onto a date_range schema."""

    def _forward(self, output_schema: str, rows: list[dict]) -> list[dict]:
        store = MagicMock()

        def select(celex_id: str, fact_name: str) -> list:
            if fact_name == "legal_assessment_period":
                return []
            fact = MagicMock()
            fact.value_md = "2002-09-17 inspection"
            return [fact]

        store.select_fact4celex.side_effect = select
        module = FactContextModule(sql_store=store)
        module.extract = MagicMock()
        module.extract.return_value.output.extracted_facts = rows
        params = FactExtractorParamVO(
            celex_id="38344_5856_3",
            target_fact_name="legal_assessment_period",
            question="When did the investigation start and end?",
            output_schema=output_schema,
            pipeline="fact_context",
            predecessors=["heideltime_event"],
        )
        return module.forward(params).output.items

    def test_pair_mapped_for_date_range_schema(self) -> None:
        """A start/end row is stored under the declared date_range key only."""
        items = self._forward("date_range", [{"start_date": "2002-09-17", "end_date": "2010-06-30"}])
        self.assertEqual(items, [{"date_range": "2002-09-17 : 2010-06-30"}])

    def test_fact_name_key_mapped_for_date_range_schema(self) -> None:
        """A row keyed by the fact name (38344_5856_3, 2026-11-26) becomes date_range."""
        rows = [{"legal_assessment_period": " 2002-09-19 : 2010-06-30 "}]
        items = self._forward("date_range", rows)
        self.assertEqual(items, [{"date_range": "2002-09-19 : 2010-06-30"}])

    def test_pair_kept_for_start_end_schema(self) -> None:
        """A schema that asks for start_date, end_date keeps the pair."""
        rows = [{"start_date": "2002", "end_date": "2010"}]
        self.assertEqual(self._forward("start_date, end_date", rows), rows)


if __name__ == "__main__":
    unittest.main()
