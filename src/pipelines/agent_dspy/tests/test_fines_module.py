"""Unit tests for ``FinesModule`` (fake store and repo, no DB, no LLM).

An empty ``fines`` value meant both "no fine imposed" and "missed" (#160):
282 of 418 empty decisions found no infringement, 123 more have no fine
wording at all. The module stores an explicit no-fine row in those cases,
decided from evidence only, and leaves every other result to the extraction.
"""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import dspy

from config.settings import settings
from pipelines.agent_dspy.dspy_protocols import FactOutput
from pipelines.agent_dspy.fact_extractor_param import FactExtractorParamVO
from pipelines.agent_dspy.universal_modules import FinesModule
from pipelines.graph.entity_graph_mapping import FAMILY_EDGE_MAP, parse_rows

_CELEX = "CELEX-31994D0815"
_NO_INFRINGEMENT = [{"fine_status": "no_fine_imposed", "basis": "no_infringement"}]
_NO_WORDING = [{"fine_status": "no_fine_imposed", "basis": "no_fine_wording"}]


def _params() -> FactExtractorParamVO:
    """Extraction params as the catalogue declares fines."""
    return FactExtractorParamVO(
        target_fact_name="fines",
        question="List all fines",
        celex_id=_CELEX,
        output_schema="company, amount",
        pipeline="fines",
        section_scope=["fines", "operative"],
        force_override=True,
    )


class _FakeStore:
    """``select_fact4celex`` stub holding one infringement value."""

    def __init__(self, infringement: str | None):
        self._infringement = infringement

    def select_fact4celex(self, celex_id: str, fact_name: str) -> list:
        if fact_name == settings.FINE_INFRINGEMENT_FACT_NAME and self._infringement is not None:
            return [SimpleNamespace(value_md=self._infringement, value_json=None)]
        return []


class FinesModuleTest(unittest.TestCase):
    """No-fine rows come from evidence; extraction results pass through."""

    _ARTICLE = [SimpleNamespace(doc_pos=585, chunk="# Article 2 the following fines are imposed")]

    def _module(self, infringement: str | None, extracted: list[dict], wording: list[str]) -> FinesModule:
        """Build the module around a stub extractor and a fake regex repo.

        Args:
            infringement: Stored ``case_commission_infringement`` value.
            extracted: Rows the extractor returns.
            wording: Matches ``select_regex_matches`` returns.

        Returns:
            The module; ``extractor`` and ``chunk_repo`` are mocks.
        """
        repo = MagicMock()
        repo.select_regex_matches.return_value = wording
        repo.select_anchored_chunks.return_value = self._ARTICLE
        extractor = MagicMock(return_value=dspy.Prediction(
            output=FactOutput(items=extracted, source="hybrid_verified")
        ))
        return FinesModule(sql_store=_FakeStore(infringement), chunk_repo=repo, extractor=extractor)

    def test_no_infringement_skips_llm(self):
        """False infringement: no-fine row, no extraction, no regex."""
        module = self._module("False", [], [])

        out = module(params=_params()).output

        self.assertEqual(out.items, _NO_INFRINGEMENT)
        self.assertEqual(out.source, "fine_status")
        module.extractor.assert_not_called()

    def test_no_infringement_with_imposed_penalty_runs_extraction(self):
        """False infringement but a penalty imposed in the text (Ford-Werke,
        Boosey & Hawkes interim measures): the extraction decides."""
        rows = [{"company": "Ford-Werke AG", "amount": "1000 ECU per day"}]
        module = self._module("False", rows, ["periodic penalty payment"])

        out = module(params=_params()).output

        self.assertEqual(out.items, rows)
        module.chunk_repo.select_regex_matches.assert_called_once_with(
            _CELEX, settings.FINE_IMPOSED_REGEX
        )

    def test_no_infringement_with_imposed_penalty_and_empty_extraction_stays_empty(self):
        """A penalty is imposed but nothing was extracted: not found, not no-fine."""
        module = self._module("False", [], ["periodic penalty payment"])

        out = module(params=_params()).output

        self.assertEqual(out.items, [])
        self.assertEqual(out.source, "hybrid_verified")

    def test_empty_extraction_without_wording(self):
        """Nothing extracted, no fine wording: no-fine row."""
        module = self._module("True", [], [])

        out = module(params=_params()).output

        self.assertEqual(out.items, _NO_WORDING)
        module.chunk_repo.select_regex_matches.assert_called_once_with(
            _CELEX, settings.FINE_WORDING_REGEX
        )

    def test_empty_extraction_with_wording_stays_empty(self):
        """Fine wording present: the empty extraction is kept as not found."""
        module = self._module("True", [{"company": "NA", "amount": "NA"}], ["fine of "])

        out = module(params=_params()).output

        self.assertEqual(out.items, [{"company": "NA", "amount": "NA"}])
        self.assertEqual(out.source, "hybrid_verified")

    def test_found_fines_pass_through(self):
        """Extracted fines are returned unchanged without a regex probe."""
        rows = [{"company": "X SA", "amount": "EUR 1 000"}]
        module = self._module("True", rows, [])

        out = module(params=_params()).output

        self.assertEqual(out.items, rows)
        module.chunk_repo.select_regex_matches.assert_not_called()

    def test_article_with_the_fines_is_required_in_the_context(self):
        """The search may drop the operative article; the extraction must get it
        on both paths (38344_5856_3 stored percentages instead of amounts)."""
        rows = [{"company": "X SA", "amount": "EUR 1 000"}]
        for infringement in ("True", "False"):
            with self.subTest(infringement=infringement):
                module = self._module(infringement, rows, ["following fines"])

                module(params=_params())

                self.assertEqual(
                    module.extractor.call_args.kwargs["required_chunks"], self._ARTICLE
                )
                module.chunk_repo.select_anchored_chunks.assert_called_once_with(
                    _CELEX,
                    section_types=["operative"],
                    anchor_regex=settings.FINE_ARTICLE_REGEX,
                    follow_regex=settings.FINE_AMOUNT_REGEX,
                    window=settings.FINE_ARTICLE_WINDOW,
                )

    def test_na_infringement_runs_extraction(self):
        """An NA infringement value never short-circuits the extraction."""
        module = self._module("NA", [{"company": "Y", "amount": "ECU 5"}], [])

        module(params=_params())

        module.extractor.assert_called_once()

    def test_no_fine_row_creates_no_graph_edge(self):
        """The no-fine row has no company, so the graph skips it."""
        self.assertEqual(parse_rows(json.dumps(_NO_INFRINGEMENT), FAMILY_EDGE_MAP["fines"]), [])

    def test_pipeline_registered(self):
        """The catalogue name resolves to the module."""
        from batch.Main_ingest_generic_facts import PIPELINE_DSPY_MODULE_CLASSES

        self.assertIs(PIPELINE_DSPY_MODULE_CLASSES["fines"], FinesModule)


if __name__ == "__main__":
    unittest.main()
