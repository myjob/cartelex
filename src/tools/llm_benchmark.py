"""Sampling, scoring and metrics for the batch extraction LLM benchmark.

Pure logic without database or LLM access; ``batch.Main_benchmark_llm`` feeds it.
Stored facts are the baseline model's output, never the answer key: accuracy is
measured against the human case index through
:mod:`pipelines.legal.human_index_recon`, everything else is agreement.
"""

import hashlib
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from scipy.stats import binomtest

from pipelines.legal.human_index_recon import (
    ExtractedFacts,
    HumanIndexRow,
    ReconResult,
    ReconStatus,
    ReconTarget,
    reconcile_row,
)
from pipelines.legal.undertaking_count import parse_roster

FACT_COMPANIES = "companies_investigated"

# Facts behind each human-indexed target.
GOLD_FACTS: dict[ReconTarget, tuple[str, ...]] = {
    ReconTarget.FIRMS: (FACT_COMPANIES,),
    ReconTarget.FORMAL_DECISION: ("case_commission_infringement",),
    ReconTarget.RESPONSIBLE_COMMISSIONER: ("case_commissioner",),
    ReconTarget.NATURE_OF_CONDUCT: (
        "infringement_category_hor_vert_lic_joint",
        "infringement_category_abuse_of_dominance",
        "infringement_category_procedural",
        "infringement_category_member_states",
    ),
}

# Facts whose question demands exactly True, False or NA.
BOOLEAN_FACTS = frozenset(
    {
        "infringement_category_procedural",
        "infringement_category_member_states",
        "infringement_category_abuse_of_dominance",
        "market_oligopoly",
        "case_commission_info_request",
        "case_commission_no_action",
        "case_commission_infringement",
        "case_commission_decision",
    }
)
_BOOLEAN_VOCABULARY = frozenset({"True", "False", "NA"})
_NA_VALUES = frozenset({"", "na", "n/a", "none", "null", "[]", "{}"})
_NOT_SCORABLE = frozenset({ReconStatus.HUMAN_BLANK, ReconStatus.NOT_COMPARABLE})
_CORRECT = frozenset({ReconStatus.AGREE, ReconStatus.EXTRACTION_SUPERSET})


class StoredFact(BaseModel):
    """One stored fact with its comparability to today's configuration."""

    model_config = ConfigDict(frozen=True)

    value_md: str | None = Field(default=None, description="Stored markdown value")
    value_json: str | None = Field(default=None, description="Stored JSON value")
    comparable: bool = Field(
        description="Same question and schema as today, run after the retrieval overhaul"
    )


class BenchPair(BaseModel):
    """One (decision, fact) extraction of the benchmark sample."""

    model_config = ConfigDict(frozen=True)

    celex_id: str = Field(description="Decision identifier")
    fact: str = Field(description="target_fact_name")
    sample: str = Field(description="'gold' (human-indexed) or 'breadth'")
    band: str = Field(description="Decision size band S, M or L")
    stored: StoredFact = Field(description="Baseline value at sampling time")
    repeat: bool = Field(default=False, description="Part of the candidate's second pass")
    control: bool = Field(default=False, description="Part of the baseline model's live control")


class RunRecord(BaseModel):
    """Outcome of one extraction by one model in one pass."""

    model: str = Field(description="Ollama model tag")
    pass_no: int = Field(description="1 or 2")
    celex_id: str = Field(description="Decision identifier")
    fact: str = Field(description="target_fact_name")
    value_md: str | None = Field(default=None, description="Rendered value, None on error")
    value_json: str | None = Field(default=None, description="JSON rows, None on error")
    source: str | None = Field(default=None, description="Context source, e.g. hybrid")
    llm_seconds: float = Field(default=0.0, description="Time inside LLM calls")
    llm_calls: int = Field(default=0, description="Number of LLM calls")
    prompt_tokens: int = Field(default=0, description="Input tokens over all calls")
    completion_tokens: int = Field(default=0, description="Output tokens over all calls")
    reasoning_chars: int = Field(default=0, description="Characters of reasoning content")
    truncated: bool = Field(default=False, description="A call hit the output token cap")
    prompt_sha: str | None = Field(default=None, description="Hash of all rendered prompts")
    error: str | None = Field(default=None, description="Exception type and message")

    @property
    def key(self) -> tuple[str, int, str, str]:
        """Return the identity used to resume a run."""
        return self.model, self.pass_no, self.celex_id, self.fact


def _fold(value: Any) -> str:
    """Return a value in comparable form: folded case, spacing and edge punctuation."""
    text = " ".join(str(value if value is not None else "").split()).strip(" .;,\"'").casefold()
    return "na" if text in _NA_VALUES else text


def _rows(value_json: str | None) -> list[Any]:
    """Decode a stored or fresh JSON value into a list of rows."""
    if not value_json:
        return []
    try:
        payload = json.loads(value_json)
    except ValueError:
        return [value_json]
    # Older rows hold JSON text inside a JSON string.
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except ValueError:
            return [payload]
    return payload if isinstance(payload, list) else [payload]


def canonical_value(value_json: str | None) -> tuple[str, ...]:
    """Reduce a value to a form that ignores format noise.

    Key names of single-key rows, row order, duplicates, case, whitespace and edge
    punctuation do not count as a difference; NA and empty results are the same.

    Args:
        value_json: JSON rows as stored in ``facts.value_json``.

    Returns:
        The sorted distinct rows; ``("na",)`` when nothing was found.
    """
    items: set[str] = set()
    for row in _rows(value_json):
        if not isinstance(row, dict):
            items.add(_fold(row))
        elif len(row) == 1:
            value = next(iter(row.values()))
            items.update(_fold(v) for v in (value if isinstance(value, list) else [value]))
        elif any(_fold(v) != "na" for v in row.values()):
            items.add(" | ".join(f"{_fold(k)}={_fold(v)}" for k, v in sorted(row.items())))
    items.discard("na")
    return tuple(sorted(items)) or ("na",)


def leading_values(value_json: str | None) -> set[str]:
    """Return the folded first column of every row, e.g. the company names.

    Args:
        value_json: JSON rows as stored in ``facts.value_json``.

    Returns:
        The distinct leading values without NA.
    """
    values: set[str] = set()
    for row in _rows(value_json):
        value = next(iter(row.values()), None) if isinstance(row, dict) else row
        values.update(_fold(v) for v in (value if isinstance(value, list) else [value]))
    return values - {"na"}


def set_f1(left: set[str], right: set[str]) -> float:
    """Return the F1 overlap of two sets; two empty sets agree fully.

    Args:
        left: First set.
        right: Second set.

    Returns:
        A value between 0.0 and 1.0.
    """
    if not left and not right:
        return 1.0
    return 2 * len(left & right) / (len(left) + len(right))


def schema_violation(value_json: str | None, fact: str, schema: str, output_type: str) -> bool:
    """Tell whether any row uses other keys than the prompt asked for.

    Args:
        value_json: JSON rows of the answer.
        fact: Fact name, the expected key when the schema is empty.
        schema: ``output_schema`` of the fact.
        output_type: ``dict`` or ``str``; ``str`` demands the key ``value``.

    Returns:
        True on a wrong, missing or additional key; an empty answer is valid.
    """
    if output_type == "str":
        expected = {"value"}
    else:
        expected = {key.strip() for key in (schema or fact).split(",") if key.strip()}
    return any(not isinstance(row, dict) or set(row) != expected for row in _rows(value_json))


def boolean_violation(value_json: str | None, fact: str) -> bool:
    """Tell whether a True/False/NA fact was answered outside that vocabulary.

    Args:
        value_json: JSON rows of the answer.
        fact: Fact name; facts that are not boolean never violate.

    Returns:
        True when a value is not exactly the string True, False or NA.
    """
    if fact not in BOOLEAN_FACTS:
        return False
    return any(
        value not in _BOOLEAN_VOCABULARY if isinstance(value, str) else True
        for row in _rows(value_json)
        for value in (row.values() if isinstance(row, dict) else [row])
    )


def score_target(
    human: HumanIndexRow, target: ReconTarget, values: dict[str, tuple[str | None, str | None]]
) -> ReconResult:
    """Compare one decision's extracted values with the human index.

    Args:
        human: The human index row.
        target: The target to score.
        values: Fact name to (value_md, value_json).

    Returns:
        The reconciliation result of the target.
    """
    facts = ExtractedFacts(
        values={n: md for n, (md, _) in values.items() if n != FACT_COMPANIES and md is not None},
        roster=parse_roster(values.get(FACT_COMPANIES, (None, None))[1]),
    )
    return next(r for r in reconcile_row(human, facts) if r.target == target)


def is_scorable(status: ReconStatus) -> bool:
    """Return True when the human index holds a usable value.

    Args:
        status: Reconciliation outcome.
    """
    return status not in _NOT_SCORABLE


def is_correct(status: ReconStatus) -> bool:
    """Return True when every human value was found; extra firms are tolerated.

    Args:
        status: Reconciliation outcome.
    """
    return status in _CORRECT


def mcnemar_exact(first_only: int, second_only: int) -> float:
    """Return the two-sided exact McNemar p-value of two paired classifiers.

    Args:
        first_only: Pairs only the first classifier got right.
        second_only: Pairs only the second classifier got right.

    Returns:
        The p-value; 1.0 without discordant pairs.
    """
    discordant = first_only + second_only
    return float(binomtest(first_only, discordant).pvalue) if discordant else 1.0


def _rank(seed: int, *parts: str) -> str:
    """Return a stable pseudo-random sort key."""
    return hashlib.sha256("|".join([str(seed), *parts]).encode()).hexdigest()


def _balanced(decisions: Iterable[str], bands: dict[str, str], count: int) -> list[str]:
    """Take decisions in the given order, alternating between size bands."""
    queues: dict[str, list[str]] = defaultdict(list)
    for celex_id in decisions:
        queues[bands[celex_id]].append(celex_id)
    chosen: list[str] = []
    while len(chosen) < count and any(queues.values()):
        for band in sorted(queues):
            if queues[band] and len(chosen) < count:
                chosen.append(queues[band].pop(0))
    return chosen


def sample_pairs(
    human: dict[str, HumanIndexRow],
    stored: dict[str, dict[str, StoredFact]],
    bands: dict[str, str],
    breadth_facts: Sequence[str],
    seed: int,
    gold_decisions: int,
    breadth_decisions: int,
    repeats: int,
    controls: int,
) -> list[BenchPair]:
    """Draw the benchmark sample.

    A gold target enters only when the human value is usable and every stored
    fact behind it is comparable. Decisions with the scarce conduct target come
    first, then those with more targets, which keeps the number of prompts small.

    Args:
        human: Human index rows by decision.
        stored: Stored facts by decision and fact name.
        bands: Size band by decision.
        breadth_facts: Facts compared by agreement only.
        seed: Sampling seed.
        gold_decisions: Number of human-indexed decisions.
        breadth_decisions: Number of those also used for the breadth facts.
        repeats: Number of pairs in the candidate's second pass.
        controls: Number of repeated pairs also run by the baseline model.

    Returns:
        The pairs, ordered by fact so that identical decisions are spread out.
    """
    eligible: dict[str, list[str]] = {}
    for celex_id, row in human.items():
        facts = stored.get(celex_id, {})
        if celex_id not in bands:
            continue
        values = {n: (f.value_md, f.value_json) for n, f in facts.items()}
        names: list[str] = []
        for target, target_facts in GOLD_FACTS.items():
            present = [n for n in target_facts if n in facts]
            if present and all(facts[n].comparable for n in present):
                if is_scorable(score_target(row, target, values).status):
                    names.append(target.value)
        if names:
            eligible[celex_id] = names

    # Few decisions have comparable conduct facts, so those are taken first.
    scarce = ReconTarget.NATURE_OF_CONDUCT.value
    ordered = sorted(
        eligible, key=lambda c: (scarce not in eligible[c], -len(eligible[c]), _rank(seed, c))
    )
    gold = _balanced(ordered, bands, gold_decisions)
    breadth = _balanced(sorted(gold, key=lambda c: _rank(seed, "breadth", c)), bands, breadth_decisions)

    chosen = [
        (celex_id, name, "gold")
        for celex_id in gold
        for target in eligible[celex_id]
        for name in GOLD_FACTS[ReconTarget(target)]
        if name in stored[celex_id]
    ]
    chosen += [(c, n, "breadth") for c in breadth for n in breadth_facts if n in stored[c]]

    by_rank = sorted(chosen, key=lambda p: _rank(seed, "repeat", p[0], p[1]))
    repeated, controlled = set(by_rank[:repeats]), set(by_rank[: min(controls, repeats)])
    chosen.sort(key=lambda p: (p[1], _rank(seed, p[0])))
    return [
        BenchPair(
            celex_id=c, fact=n, sample=s, band=bands[c], stored=stored[c][n],
            repeat=(c, n, s) in repeated, control=(c, n, s) in controlled,
        )
        for c, n, s in chosen
    ]
