"""Unit tests for ``CartelLegalPeriodMatchModule`` (fake store, no DB, no LLM)."""

import unittest
import uuid
from types import SimpleNamespace

from pipelines.agent_dspy.fact_extractor_param import FactExtractorParamVO
from pipelines.agent_dspy.universal_modules import CartelLegalPeriodMatchModule

_TARGET = "cartel_period_matches_legal_assessment"
_CELEX = "CELEX-31994D0985"


class _FakeStore:
    """Minimal ``select_fact4celex`` stub returning per-name fact rows."""

    def __init__(self, facts: dict[str, list]):
        self._facts = facts

    def select_fact4celex(self, celex_id: str, fact_name: str) -> list:
        return self._facts.get(fact_name, [])


def _row(value_md: str, value_json: object = None) -> SimpleNamespace:
    """A stand-in fact row carrying an id and ``value_md``."""
    return SimpleNamespace(id=uuid.uuid4(), value_md=value_md, value_json=value_json)


def _params(force_override: bool = True) -> FactExtractorParamVO:
    """Build extraction params for the period-match fact."""
    return FactExtractorParamVO(
        target_fact_name=_TARGET,
        question="Do the periods start within 12 months?",
        celex_id=_CELEX,
        output_schema="",
        pipeline="period_match",
        force_override=force_override,
    )


class TestCartelLegalPeriodMatchModule(unittest.TestCase):
    """The module compares the latest stored period starts and records lineage."""

    def test_close_starts_answer_true_with_lineage(self):
        cartel = _row("1990 : 1994-05-28")
        legal = _row("1989-04-28 : 1994-12-21")
        store = _FakeStore(
            {"cartel_period": [_row("1970 : 1971"), cartel], "legal_assessment_period": [legal]}
        )

        out = CartelLegalPeriodMatchModule(sql_store=store).forward(_params()).output

        self.assertEqual(out.items, [{_TARGET: "True"}])
        self.assertEqual(out.source, "period_match")
        self.assertEqual(
            [(s.description, s.source_fact_id, s.relation_type) for s in out.lineage_sources],
            [
                ("fact:cartel_period", cartel.id, "derived_from"),
                ("fact:legal_assessment_period", legal.id, "derived_from"),
            ],
        )

    def test_distant_starts_answer_false(self):
        store = _FakeStore(
            {
                "cartel_period": [_row("1997-01-23 : 2002-09-12")],
                "legal_assessment_period": [_row("1999-05-06 : 2002-11-14")],
            }
        )
        out = CartelLegalPeriodMatchModule(sql_store=store).forward(_params()).output
        self.assertEqual(out.items, [{_TARGET: "False"}])

    def test_na_cartel_period_answers_na_and_keeps_lineage(self):
        legal = _row("1999-05-06 : 2002-11-14")
        store = _FakeStore({"cartel_period": [_row("NA")], "legal_assessment_period": [legal]})

        out = CartelLegalPeriodMatchModule(sql_store=store).forward(_params()).output

        self.assertEqual(out.items, [{_TARGET: "NA"}])
        self.assertEqual(len(out.lineage_sources), 2)

    def test_absent_inputs_answer_na_without_lineage(self):
        out = CartelLegalPeriodMatchModule(sql_store=_FakeStore({})).forward(_params()).output
        self.assertEqual(out.items, [{_TARGET: "NA"}])
        self.assertIsNone(out.lineage_sources)

    def test_existing_fact_short_circuits_without_force(self):
        stored = [{_TARGET: "False"}]
        store = _FakeStore({_TARGET: [_row("False", stored)]})

        out = CartelLegalPeriodMatchModule(sql_store=store).forward(_params(force_override=False)).output

        self.assertEqual(out.items, stored)


if __name__ == "__main__":
    unittest.main()
