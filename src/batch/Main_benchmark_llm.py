"""
Benchmark a candidate LLM against the stored facts of the batch extraction model.

``sample`` freezes the (decision, fact) pairs with their stored values, ``run``
extracts them with one model through the production DSPy modules, ``report``
scores the results and writes the workbook. Logic: :mod:`tools.llm_benchmark`.

Nothing is persisted: every database connection is read-only and the fact
ingestor is never constructed. Results are appended to a JSONL file per
benchmark, so an interrupted run continues where it stopped.

Usage
-----
    .venv/bin/python -m batch.Main_benchmark_llm sample --dir reports/llm_benchmark_20261231
    .venv/bin/python -m batch.Main_benchmark_llm run --dir ... --model qwen4-opencode:128k --subset repeat
    .venv/bin/python -m batch.Main_benchmark_llm run --dir ... --model qwen3-coder:30b --subset control
    .venv/bin/python -m batch.Main_benchmark_llm report --dir ...
"""

import argparse
import functools
import hashlib
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

import dspy
from dspy.lm15 import ThinkingPart
from dspy.utils.callback import BaseCallback
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from batch.Main_recon_human_index import read_human_index, to_index_rows
from config.llm_factory import LlmProfile, create_lm
from config.llm_thinking import THINKING_DISABLED
from config.ollama_health_gate import ThermalAbort, build_thermal_gate
from config.settings import settings
from extract.rag.hybrid_search import HybridSearch
from extract.rag.ranker.ranker_factory import create_ranker
from pipelines.agent_dspy.fact_extractor_param import FactExtractorParamVO, load_structs
from pipelines.agent_dspy.universal_modules import SignatureBlockModule, UniversalFactModule
from pipelines.legal.human_index_recon import HumanIndexRow, size_band
from pipelines.rag.pgvector.chunk_repository import ChunkRepository
from pipelines.rag.pgvector.embeddings.qwen3_embedding import Qwen3OllamaEmbeddings
from pipelines.rag.pgvector.fact_repository import FactRepository
from pipelines.rag.pgvector.human_index_recon_repository import HumanIndexReconRepository
from pipelines.rag.pgvector.session import make_engine
from tools.llm_benchmark import GOLD_FACTS, BenchPair, RunRecord, StoredFact, sample_pairs
from tools.llm_benchmark_report import write_report
from tools.markdown_utils import format_fact_to_markdown

logger = logging.getLogger("benchmark_llm")

SAMPLE_FILE = "sample.json"
RESULTS_FILE = "results.jsonl"
PIPELINE_UNIVERSAL = "universal"
PIPELINE_SIGNATURE = "signature_block"
# Retrieval overhaul (lexical leg, RRF, reranker); older facts saw other contexts.
COMPARABLE_FROM = "2026-07-05"
SEED = 11
GOLD_DECISIONS = 100
BREADTH_DECISIONS = 10
REPEATS = 200
CONTROLS = 150

_SELECT_STORED = text(
    """
    WITH latest AS (
        SELECT DISTINCT ON (target_fact_name, celex_id)
               target_fact_name, celex_id, question, output_schema, created_at
        FROM celex_facts.fact_ingestion_audit_trail
        WHERE success AND target_fact_name = ANY(:names)
        ORDER BY target_fact_name, celex_id, created_at DESC
    )
    SELECT f.celex_id, f.name, f.value_md, f.value_json,
           l.question, l.output_schema, l.created_at >= CAST(:since AS date) AS recent
    FROM celex_facts.facts f
    LEFT JOIN latest l ON l.target_fact_name = f.name AND l.celex_id = f.celex_id
    WHERE f.name = ANY(:names)
    """
)


def enforce_read_only() -> None:
    """Make every database connection of this process read-only."""

    @event.listens_for(Engine, "connect")
    def _read_only(dbapi_connection: Any, _record: Any) -> None:
        dbapi_connection.read_only = True


def benchmark_structs() -> dict[str, dict]:
    """Return the catalogue entries answered by a single extraction prompt.

    Returns:
        Entries of the universal and signature-block pipelines by fact name.
    """
    return {
        s["target_fact_name"]: s
        for s in load_structs(settings.FACT_EXTRACTOR_CONFIG_DIR)
        if s.get("pipeline", PIPELINE_UNIVERSAL).strip() in (PIPELINE_UNIVERSAL, PIPELINE_SIGNATURE)
    }


def _normalise(value: str | None) -> str:
    """Collapse whitespace so that YAML reflows do not count as a change."""
    return " ".join((value or "").split())


def load_stored(engine: Engine, structs: dict[str, dict]) -> dict[str, dict[str, StoredFact]]:
    """Read the stored facts and mark which are comparable to today's prompts.

    Args:
        engine: Database engine.
        structs: Catalogue entries by fact name.

    Returns:
        Stored facts by decision and fact name.
    """
    stored: dict[str, dict[str, StoredFact]] = {}
    params = {"names": list(structs), "since": COMPARABLE_FROM}
    with engine.connect() as conn:
        for row in conn.execute(_SELECT_STORED, params):
            struct = structs[row.name]
            same = _normalise(row.question) == _normalise(struct.get("question")) and _normalise(
                row.output_schema
            ) == _normalise(struct.get("output_schema"))
            stored.setdefault(row.celex_id, {})[row.name] = StoredFact(
                value_md=row.value_md, value_json=row.value_json, comparable=bool(same and row.recent)
            )
    return stored


def load_human() -> dict[str, HumanIndexRow]:
    """Return the human index rows by decision.

    Raises:
        FileNotFoundError: If the workbook does not exist.
    """
    rows, _ = to_index_rows(read_human_index(settings.HUMAN_INDEX_XLSX_PATH))
    return {row.celex_id: row for row in rows}


def draw_sample(directory: Path) -> list[BenchPair]:
    """Freeze the benchmark sample in ``directory``.

    Args:
        directory: Benchmark directory, created when missing.

    Returns:
        The sampled pairs.

    Raises:
        FileExistsError: If the directory already holds a sample.
    """
    path = directory / SAMPLE_FILE
    if path.exists():
        raise FileExistsError(f"{path} exists; results would no longer match a new sample")
    engine = make_engine()
    structs = benchmark_structs()
    tokens = HumanIndexReconRepository(engine=engine).select_content_tokens()
    bands = {
        celex_id: band.value
        for celex_id, total in tokens.items()
        if (band := size_band(
            total, settings.SIZE_BAND_MEDIUM_FROM_TOKENS, settings.SIZE_BAND_LARGE_FROM_TOKENS
        ))
    }
    gold_facts = {name for names in GOLD_FACTS.values() for name in names}
    pairs = sample_pairs(
        load_human(), load_stored(engine, structs), bands,
        [name for name in structs if name not in gold_facts],
        seed=SEED, gold_decisions=GOLD_DECISIONS, breadth_decisions=BREADTH_DECISIONS,
        repeats=REPEATS, controls=CONTROLS,
    )
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([p.model_dump() for p in pairs], ensure_ascii=False, indent=1))
    return pairs


def load_sample(directory: Path) -> list[BenchPair]:
    """Read the frozen sample.

    Args:
        directory: Benchmark directory.
    """
    return [BenchPair(**p) for p in json.loads((directory / SAMPLE_FILE).read_text())]


def load_results(directory: Path) -> list[RunRecord]:
    """Read all results so far; empty when there are none.

    Args:
        directory: Benchmark directory.
    """
    path = directory / RESULTS_FILE
    if not path.exists():
        return []
    return [RunRecord.model_validate_json(line) for line in path.read_text().splitlines() if line]


class LmMeter(BaseCallback):
    """Times every LLM call, so that retrieval stays out of the latency."""

    def __init__(self) -> None:
        """Start with no recorded call."""
        self._started: dict[str, float] = {}
        self.seconds: list[float] = []

    def on_lm_start(self, call_id: str, instance: Any, inputs: dict[str, Any]) -> None:
        """Remember when the call began."""
        self._started[call_id] = time.perf_counter()

    def on_lm_end(
        self, call_id: str, outputs: dict[str, Any] | None, exception: Exception | None = None
    ) -> None:
        """Record the duration, for failed calls as well."""
        self.seconds.append(time.perf_counter() - self._started.pop(call_id))


class _NoReferences(dspy.Module):
    """Replaces the reference lookup, which never changes the extracted value."""

    def forward(self, **_: Any) -> dspy.Prediction:
        """Return no supporting positions."""
        return dspy.Prediction(output=dspy.Prediction(doc_positions=[]))


def build_agents() -> dict[str, dspy.Module]:
    """Build the two production modules the benchmark exercises.

    ``CelexDatabaseToolkit`` is bypassed because its constructor issues DDL and
    its embedding cache writes to the database; the parts it wires are the same.

    Returns:
        The modules by pipeline name.
    """
    repo = FactRepository()
    chunk_repo = ChunkRepository()
    embed_query = functools.cache(Qwen3OllamaEmbeddings().embed_query)
    searcher = HybridSearch(repo=chunk_repo, ranker=create_ranker(), embed_query=embed_query)
    universal = UniversalFactModule(sql_store=repo, searcher=searcher, chunk_repo=chunk_repo)
    universal.find_doc_references = _NoReferences()
    signature = SignatureBlockModule(sql_store=repo, chunk_repo=chunk_repo, fallback=universal)
    return {PIPELINE_UNIVERSAL: universal, PIPELINE_SIGNATURE: signature}


def _call_stats(lm: dspy.LM, meter: LmMeter, calls_before: int) -> dict[str, Any]:
    """Summarise the LLM calls of one extraction from the LM history."""
    entries = lm.history[calls_before:]
    responses = [e["response"] for e in entries if e.get("response") is not None]
    prompts = json.dumps([e.get("messages") or e.get("prompt") for e in entries], default=str)
    usage = [dict(e.get("usage") or {}) for e in entries]
    return {
        "llm_seconds": round(sum(meter.seconds), 3),
        "llm_calls": len(meter.seconds),
        "prompt_tokens": sum(u.get("prompt_tokens") or 0 for u in usage),
        "completion_tokens": sum(u.get("completion_tokens") or 0 for u in usage),
        "reasoning_chars": sum(
            len(part.text or "") for r in responses for part in r.message.parts_of(ThinkingPart)
        ),
        "truncated": any(r.finish_reason == "length" for r in responses),
        "prompt_sha": hashlib.sha256(prompts.encode()).hexdigest()[:16] if entries else None,
    }


def extract_one(
    agent: dspy.Module, params: FactExtractorParamVO, lm: dspy.LM, model: str, pass_no: int
) -> RunRecord:
    """Extract one fact and record value, latency and failures.

    Args:
        agent: Production module of the fact's pipeline.
        params: Extraction parameters, forced past the stored value.
        lm: Language model under test.
        model: Model tag for the record.
        pass_no: Pass number for the record.

    Returns:
        The record; an exception becomes ``error`` because failures are a result.
    """
    meter = LmMeter()
    lm.history.clear()
    outcome: dict[str, Any]
    with dspy.context(lm=lm, callbacks=[meter], adapter=dspy.ChatAdapter()):
        try:
            output = agent(params=params).output
            outcome = {
                "value_md": format_fact_to_markdown(output.items).strip() or "NA",
                "value_json": json.dumps(output.items, ensure_ascii=False, default=str),
                "source": output.source,
            }
        except Exception as exc:  # noqa: BLE001 - any failure is a benchmark result
            logger.warning("%s of %s failed: %s", params.target_fact_name, params.celex_id, exc)
            outcome = {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    return RunRecord(
        model=model, pass_no=pass_no, celex_id=params.celex_id, fact=params.target_fact_name,
        **outcome, **_call_stats(lm, meter, 0),
    )


def run_model(directory: Path, model: str, subset: str, passes: list[int], limit: int | None) -> None:
    """Run one model over the sample and append the results.

    Args:
        directory: Benchmark directory with a frozen sample.
        model: Ollama model tag.
        subset: ``repeat``: pass 1 covers all pairs, pass 2 the repeats;
            ``control``: both passes cover the control pairs.
        passes: Pass numbers to run, in order.
        limit: Maximum number of pairs per pass, for smoke tests.

    Raises:
        SystemExit: If the server stays too hot; a restart resumes the run.
    """
    pairs = load_sample(directory)
    if subset == "control":
        pairs = [p for p in pairs if p.control]
    done = {record.key for record in load_results(directory)}
    structs = benchmark_structs()
    agents = build_agents()
    lm = create_lm(
        LlmProfile(
            name="benchmark", provider="ollama", model_id=model, cache=False,
            thinking_mode=THINKING_DISABLED, temperature=settings.LLM_TEMPERATURE,
        )
    )
    gate = build_thermal_gate(dry_run=False, disabled=False)
    lm("Reply with OK.")  # loads the model, so that no measured call pays for it

    with (directory / RESULTS_FILE).open("a", encoding="utf-8") as sink:
        for pass_no in passes:
            todo = [p for p in pairs if pass_no == 1 or p.repeat][:limit]
            todo = [p for p in todo if (model, pass_no, p.celex_id, p.fact) not in done]
            logger.info("%s pass %d: %d extraction(s) to run", model, pass_no, len(todo))
            for index, pair in enumerate(todo, start=1):
                if gate is not None:
                    try:
                        gate.check_or_wait()
                    except ThermalAbort as abort:
                        raise SystemExit(f"Thermal abort, rerun to resume: {abort}") from abort
                struct = structs[pair.fact]
                params = FactExtractorParamVO.from_yaml_struct(pair.celex_id, struct, force_override=True)
                agent = agents[struct.get("pipeline", PIPELINE_UNIVERSAL).strip()]
                record = extract_one(agent, params, lm, model, pass_no)
                sink.write(record.model_dump_json() + "\n")
                sink.flush()
                if index % 25 == 0 or index == len(todo):
                    logger.info("%s pass %d: %d/%d", model, pass_no, index, len(todo))


def main() -> None:
    """Parse the command line and run the chosen step."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("step", choices=["sample", "run", "report"])
    parser.add_argument("--dir", type=Path, required=True, help="Benchmark directory")
    parser.add_argument("--model", help="Ollama model tag (run)")
    parser.add_argument("--subset", choices=["repeat", "control"], default="repeat")
    parser.add_argument("--passes", type=int, nargs="+", default=[1, 2])
    parser.add_argument("--limit", type=int, help="Pairs per pass, for smoke tests")
    parser.add_argument("--candidate", default="qwen4-opencode:128k", help="Candidate model (report)")
    parser.add_argument("--baseline", default="qwen3-coder:30b", help="Baseline model (report)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stdout)

    enforce_read_only()
    match args.step:
        case "sample":
            logger.info("Sampled %d pairs", len(draw_sample(args.dir)))
        case "run":
            if not args.model:
                parser.error("run needs --model")
            run_model(args.dir, args.model, args.subset, args.passes, args.limit)
        case "report":
            write_report(
                args.dir, load_sample(args.dir), load_results(args.dir), load_human(),
                benchmark_structs(), args.candidate, args.baseline,
            )


if __name__ == "__main__":
    main()
