"""Unit tests for ``ReportRouteModule`` (fake store, no DB, no LLM)."""

import json
import unittest
import uuid
from types import SimpleNamespace

from pipelines.agent_dspy.fact_extractor_param import FactExtractorParamVO
from pipelines.agent_dspy.universal_modules import ReportRouteModule


class _FakeStore:
    """Minimal ``select_fact4celex`` stub returning per-name fact rows."""

    def __init__(self, facts: dict[str, list]):
        self._facts = facts

    def select_fact4celex(self, celex_id: str, fact_name: str) -> list:
        return self._facts.get(fact_name, [])


def _row(value_json: object) -> SimpleNamespace:
    """A stand-in fact row carrying an id and ``value_json``."""
    return SimpleNamespace(id=uuid.uuid4(), value_md="x", value_json=value_json)


def _run(facts: dict[str, list], force_override: bool = True):
    """Run the module over ``facts`` and return its ``FactOutput``."""
    params = FactExtractorParamVO(
        target_fact_name="report_route", question="route?", celex_id="CELEX-1", output_schema="",
        pipeline="report_route", force_override=force_override,
    )
    return ReportRouteModule(sql_store=_FakeStore(facts)).forward(params).output


def _routes(**rows: list[dict]) -> dict[str, list]:
    """Store all route facts, empty unless given, plus a leniency applicant."""
    facts = {f"report_route_{name}": [_row(json.dumps(rows.get(name, [])))]
             for name in ("notification", "complaint", "commission", "leniency")}
    return facts | {"leniency_applicants": [_row('[{"company": "C"}]')]}


class TestReportRouteModule(unittest.TestCase):
    COMPLAINT = [{"complainant": "B", "date": "1982"}]
    LENIENCY = [{"applicant": "C", "date": "1999", "triggered_case": "yes"}]

    def test_combines_rows_and_records_only_filled_routes_as_lineage(self):
        """An empty route row is unverified and would weaken the derived verdict."""
        facts = _routes(complaint=self.COMPLAINT)
        out = _run(facts)
        self.assertEqual(out.items, [{"report_route": "Complaint"}])
        self.assertEqual(out.source, "report_route")
        self.assertEqual(
            [(s.description, s.source_fact_id, s.relation_type) for s in out.lineage_sources],
            [("fact:report_route_complaint", facts["report_route_complaint"][0].id, "derived_from")],
        )

    def test_accepts_decoded_json(self):
        facts = _routes() | {"report_route_complaint": [_row(self.COMPLAINT)]}
        self.assertEqual(_run(facts).items, [{"report_route": "Complaint"}])

    def test_all_routes_empty_answer_na(self):
        out = _run(_routes())
        self.assertEqual(out.items, [{"report_route": "NA"}])
        self.assertIsNone(out.lineage_sources)

    def test_unextracted_route_raises_instead_of_storing_na(self):
        for name in ("notification", "complaint", "commission"):
            facts = _routes()
            del facts[f"report_route_{name}"]
            with self.subTest(missing=name), self.assertRaisesRegex(ValueError, f"report_route_{name}"):
                _run(facts)

    def test_leniency_is_optional(self):
        """The leniency question is skipped when nobody applied."""
        facts = _routes(complaint=self.COMPLAINT)
        del facts["report_route_leniency"]
        self.assertEqual(_run(facts).items, [{"report_route": "Complaint"}])

    def test_stale_leniency_row_without_applicants_is_ignored(self):
        self.assertEqual(_run(_routes(leniency=self.LENIENCY)).items, [{"report_route": "Leniency"}])
        for applicants in ([], [_row("[]")]):
            with self.subTest(applicants=applicants):
                facts = _routes(leniency=self.LENIENCY) | {"leniency_applicants": applicants}
                self.assertEqual(_run(facts).items, [{"report_route": "NA"}])

    def test_existing_value_is_served(self):
        stored = [{"report_route": "Leniency"}]
        out = _run(_routes(complaint=self.COMPLAINT) | {"report_route": [_row(stored)]}, False)
        self.assertEqual(out.items, stored)


if __name__ == "__main__":
    unittest.main()
