"""Unit tests for ``SignatureBlockModule`` (fake store and repo, no DB, no LLM).

``case_commissioner`` was empty for 268 decisions written before the closing
reserve; in 96 of them the "For the Commission" signature sits before annexes,
outside the last two chunks. The module reads the signature chunk wherever it
is and falls back to the regular hybrid path when there is none or the chunk
yields no name (#376).
"""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import dspy

from config.settings import settings
from extract.rag.models.chunk_vo import ChunkVo
from pipelines.agent_dspy.dspy_protocols import FactOutput
from pipelines.agent_dspy.fact_extractor_param import FactExtractorParamVO
from pipelines.agent_dspy.universal_modules import SignatureBlockModule

_CELEX = "39824_6567_14"
_TARGET = "case_commissioner"


def _params() -> FactExtractorParamVO:
    """Extraction params as the catalogue declares case_commissioner."""
    return FactExtractorParamVO(
        target_fact_name=_TARGET,
        question="Who was the commissioner?",
        celex_id=_CELEX,
        output_schema="",
        output_type="str",
        pipeline="signature_block",
        force_override=True,
    )


def _chunk(doc_pos: int, text: str = "For the Commission\nMargrethe VESTAGER\nMember of the Commission") -> ChunkVo:
    """A chunk as ``keyword_search`` returns it."""
    return ChunkVo(
        id=f"c{doc_pos}", celex_id=_CELEX, chunk=text,
        origin="sql_keyword", similarity=0.5, doc_pos=doc_pos,
    )


class SignatureBlockModuleTest(unittest.TestCase):
    """The signature chunk feeds the extraction; misses use the fallback."""

    def _module(self, chunks: list[ChunkVo], extracted: list[dict]) -> SignatureBlockModule:
        """Build the module with a fake repo, a stub extractor and a fallback.

        Args:
            chunks: What ``keyword_search`` returns.
            extracted: Rows the stub extraction returns.

        Returns:
            The module; ``fallback`` and ``extract`` are mocks.
        """
        repo = MagicMock()
        repo.keyword_search.return_value = chunks
        fallback = MagicMock(return_value=dspy.Prediction(
            output=FactOutput(items=[{_TARGET: "from fallback"}], source="hybrid")
        ))
        module = SignatureBlockModule(sql_store=MagicMock(), chunk_repo=repo, fallback=fallback)
        module.extract = MagicMock(return_value=SimpleNamespace(
            output=SimpleNamespace(extracted_facts=extracted)
        ))
        return module

    def test_signature_chunk_feeds_extraction(self):
        """The name comes from the signature chunk, referenced by doc_pos."""
        module = self._module([_chunk(170)], [{_TARGET: "Margrethe VESTAGER"}])

        out = module(params=_params()).output

        self.assertEqual(out.items, [{_TARGET: "Margrethe VESTAGER"}])
        self.assertEqual(out.source, "signature_block")
        self.assertEqual(out.references_doc, [170])
        self.assertIn("[doc_pos: 170]", module.extract.call_args.kwargs["context"])
        module.chunk_repo.keyword_search.assert_called_once_with(_CELEX, settings.SIGNATURE_BLOCK_KEYWORD)
        module.fallback.assert_not_called()

    def test_no_signature_chunk_uses_fallback(self):
        """No "For the Commission" in the text: the hybrid path answers."""
        module = self._module([], [])
        params = _params()

        out = module(params=params).output

        self.assertEqual(out.items, [{_TARGET: "from fallback"}])
        module.fallback.assert_called_once_with(params=params)
        module.extract.assert_not_called()

    def test_na_from_signature_chunk_uses_fallback(self):
        """The name split into the next chunk: NA falls back, not stored."""
        module = self._module([_chunk(170, "For the Commission")], [{_TARGET: "NA"}])

        out = module(params=_params()).output

        self.assertEqual(out.items, [{_TARGET: "from fallback"}])

    def test_caps_chunks_at_setting(self):
        """Only the configured number of signature chunks reach the prompt."""
        module = self._module([_chunk(p) for p in (90, 80, 70, 60, 50)], [{_TARGET: "X"}])

        module(params=_params())

        context = module.extract.call_args.kwargs["context"]
        self.assertEqual(context.count("[doc_pos:"), settings.SIGNATURE_BLOCK_MAX_CHUNKS)

    def test_pipeline_registered(self):
        """The catalogue name resolves to the module."""
        from batch.Main_ingest_generic_facts import PIPELINE_DSPY_MODULE_CLASSES

        self.assertIs(PIPELINE_DSPY_MODULE_CLASSES["signature_block"], SignatureBlockModule)


if __name__ == "__main__":
    unittest.main()
