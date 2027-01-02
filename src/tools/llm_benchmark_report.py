"""Workbook and summary tables of the batch LLM benchmark."""

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import polars as pl
import xlsxwriter

from pipelines.legal.human_index_recon import HumanIndexRow, ReconResult, ReconStatus
from tools.llm_benchmark import (
    GOLD_FACTS,
    BenchPair,
    RunRecord,
    boolean_violation,
    canonical_value,
    is_correct,
    is_scorable,
    leading_values,
    mcnemar_exact,
    schema_violation,
    score_target,
    set_f1,
)

logger = logging.getLogger(__name__)

WORKBOOK_FILE = "llm_benchmark.xlsx"
SUMMARY_FILE = "summary.md"
_EXCEL_CELL_LIMIT = 32000

Index = dict[tuple[int, str, str], RunRecord]


def _index(results: Sequence[RunRecord], model: str) -> Index:
    """Index one model's records by pass, decision and fact."""
    return {(r.pass_no, r.celex_id, r.fact): r for r in results if r.model == model}


def accuracy_rows(
    pairs: Sequence[BenchPair], human: dict[str, HumanIndexRow], candidate: Index
) -> list[dict[str, Any]]:
    """Score stored and candidate values of every gold target.

    Args:
        pairs: Benchmark sample.
        human: Human index rows by decision.
        candidate: Candidate records.

    Returns:
        One row per (decision, target); targets with a missing candidate run
        are left out, failed extractions count as wrong.
    """
    gold = {(p.celex_id, p.fact): p for p in pairs if p.sample == "gold"}
    rows: list[dict[str, Any]] = []
    for celex_id in dict.fromkeys(c for c, _ in gold):
        for target, names in GOLD_FACTS.items():
            present = [n for n in names if (celex_id, n) in gold]
            records = [candidate.get((1, celex_id, n)) for n in present]
            if not present or any(r is None for r in records):
                continue
            stored = {n: gold[celex_id, n].stored for n in present}
            base: ReconResult = score_target(
                human[celex_id], target, {n: (s.value_md, s.value_json) for n, s in stored.items()}
            )
            cand = score_target(
                human[celex_id], target, {r.fact: (r.value_md, r.value_json) for r in records if r}
            )
            if not is_scorable(base.status):
                continue
            rows.append(
                {
                    "celex_id": celex_id, "band": gold[celex_id, present[0]].band,
                    "target": target.value, "human": base.human_raw,
                    "stored_value": base.extracted_raw, "candidate_value": cand.extracted_raw,
                    "stored_status": base.status.value, "candidate_status": cand.status.value,
                    "stored_correct": is_correct(base.status), "candidate_correct": is_correct(cand.status),
                    "stored_exact": base.status == ReconStatus.AGREE,
                    "candidate_exact": cand.status == ReconStatus.AGREE,
                    "candidate_error": "; ".join(r.error for r in records if r and r.error) or None,
                }
            )
    return rows


def accuracy_summary(rows: pl.DataFrame, by: str) -> pl.DataFrame:
    """Aggregate accuracy and the paired test per group, with a total row.

    Args:
        rows: Output of :func:`accuracy_rows`.
        by: Grouping column, ``target`` or ``band``.

    Returns:
        One row per group plus ``all``.
    """
    out: list[dict[str, Any]] = []
    groups = [(key[0], frame) for key, frame in rows.group_by(by, maintain_order=True)]
    for name, frame in [*sorted(groups, key=lambda g: str(g[0])), ("all", rows)]:
        s, c = frame["stored_correct"], frame["candidate_correct"]
        stored_only, candidate_only = int((s & ~c).sum()), int((~s & c).sum())
        out.append(
            {
                by: name, "n": frame.height,
                "stored_correct": round(float(s.mean()), 3), "candidate_correct": round(float(c.mean()), 3),
                "stored_exact": round(float(frame["stored_exact"].mean()), 3),
                "candidate_exact": round(float(frame["candidate_exact"].mean()), 3),
                "only_stored_correct": stored_only, "only_candidate_correct": candidate_only,
                "p_mcnemar": round(mcnemar_exact(stored_only, candidate_only), 4),
            }
        )
    return pl.DataFrame(out)


def agreement_rows(pairs: Sequence[BenchPair], candidate: Index, control: Index) -> list[dict[str, Any]]:
    """Compare candidate and live control with the stored value per pair.

    Args:
        pairs: Benchmark sample.
        candidate: Candidate records.
        control: Live baseline records.

    Returns:
        One row per pair with a successful candidate run.
    """
    rows: list[dict[str, Any]] = []
    for p in pairs:
        rec, live = candidate.get((1, p.celex_id, p.fact)), control.get((1, p.celex_id, p.fact))
        if rec is None or rec.error:
            continue
        stored, value = canonical_value(p.stored.value_json), canonical_value(rec.value_json)
        live_ok = live is not None and live.error is None
        rows.append(
            {
                "celex_id": p.celex_id, "fact": p.fact, "sample": p.sample, "band": p.band,
                "comparable": p.stored.comparable, "same": stored == value,
                "overlap_f1": round(set_f1(leading_values(p.stored.value_json), leading_values(rec.value_json)), 3),
                "stored_na": stored == ("na",), "candidate_na": value == ("na",),
                "live_baseline_same_as_stored": canonical_value(live.value_json) == stored if live_ok else None,
                "live_baseline_same_as_candidate": canonical_value(live.value_json) == value if live_ok else None,
                "stored_value": p.stored.value_md, "candidate_value": rec.value_md,
                "live_baseline_value": live.value_md if live_ok else None,
            }
        )
    return rows


def model_summary(
    name: str, index: Index, structs: dict[str, dict], keys: set[tuple[str, str]] | None = None
) -> dict[str, Any]:
    """Compute performance and stability figures of one model.

    Args:
        name: Label of the row.
        index: The model's records.
        structs: Catalogue entries by fact name.
        keys: Restrict to these (decision, fact) pairs, so that two models are
            compared on identical work.

    Returns:
        One summary row.
    """
    chosen = {k: r for k, r in index.items() if keys is None or (k[1], k[2]) in keys}
    records = list(chosen.values())
    ok = [r for r in records if not r.error]
    seconds = pl.Series([r.llm_seconds for r in ok], dtype=pl.Float64)
    twins = [(chosen.get((1, c, f)), r) for (p, c, f), r in chosen.items() if p == 2]
    clean = [(a, b) for a, b in twins if a and not a.error and not b.error]
    same_prompt = [(a, b) for a, b in clean if a.prompt_sha == b.prompt_sha]
    tokens, total_seconds = sum(r.completion_tokens for r in ok), sum(r.llm_seconds for r in ok)

    def share(hits: int, total: int) -> float | None:
        return round(hits / total, 3) if total else None

    return {
        "model": name, "extractions": len(records), "errors": len(records) - len(ok),
        "timeouts": sum("timeout" in (r.error or "").lower() for r in records),
        "extra_llm_calls": sum(r.llm_calls > 1 for r in ok), "truncated": sum(r.truncated for r in records),
        "reasoning_chars": sum(r.reasoning_chars for r in records),
        "schema_violation": share(
            sum(
                schema_violation(
                    r.value_json, r.fact, structs[r.fact].get("output_schema", ""),
                    structs[r.fact].get("output_type", "dict"),
                )
                for r in ok
            ),
            len(ok),
        ),
        "boolean_violation": sum(boolean_violation(r.value_json, r.fact) for r in ok),
        "na_answers": share(sum(canonical_value(r.value_json) == ("na",) for r in ok), len(ok)),
        "repeat_pairs": len(clean), "repeat_same_prompt": len(same_prompt),
        "repeat_same_value": share(
            sum(canonical_value(a.value_json) == canonical_value(b.value_json) for a, b in clean), len(clean)
        ),
        "repeat_same_value_on_same_prompt": share(
            sum(canonical_value(a.value_json) == canonical_value(b.value_json) for a, b in same_prompt),
            len(same_prompt),
        ),
        "sec_median": round(seconds.median() or 0.0, 2), "sec_p90": round(seconds.quantile(0.9) or 0.0, 2),
        "sec_max": round(seconds.max() or 0.0, 2),
        "output_tokens_median": pl.Series([r.completion_tokens for r in ok], dtype=pl.Int64).median(),
        "output_tokens_per_sec_incl_prefill": round(tokens / total_seconds, 1) if total_seconds else None,
    }


def _write_sheet(workbook: xlsxwriter.Workbook, name: str, frame: pl.DataFrame) -> None:
    """Write one frame with frozen header; long texts are cut at Excel's limit."""
    frame = frame.with_columns(pl.col(pl.String).str.slice(0, _EXCEL_CELL_LIMIT))
    frame.write_excel(workbook=workbook, worksheet=name, freeze_panes=(1, 0), column_widths=140)


def write_report(
    directory: Path,
    pairs: Sequence[BenchPair],
    results: Sequence[RunRecord],
    human: dict[str, HumanIndexRow],
    structs: dict[str, dict],
    candidate_model: str,
    baseline_model: str,
) -> None:
    """Write the workbook and the markdown summary tables.

    Args:
        directory: Output directory.
        pairs: Benchmark sample.
        results: All run records.
        human: Human index rows by decision.
        structs: Catalogue entries by fact name.
        candidate_model: Tag of the candidate.
        baseline_model: Tag of the live control.
    """
    candidate, control = _index(results, candidate_model), _index(results, baseline_model)
    accuracy = pl.DataFrame(accuracy_rows(pairs, human, candidate), infer_schema_length=None)
    agreement = pl.DataFrame(agreement_rows(pairs, candidate, control), infer_schema_length=None)
    control_keys = {(p.celex_id, p.fact) for p in pairs if p.control}
    models = pl.DataFrame(
        [
            model_summary(f"{candidate_model} (all)", candidate, structs),
            model_summary(f"{candidate_model} (control pairs)", candidate, structs, control_keys),
            model_summary(f"{baseline_model} (control pairs)", control, structs, control_keys),
        ],
        infer_schema_length=None,
    )
    means = [
        pl.len().alias("n"), pl.col("same").mean().round(3), pl.col("overlap_f1").mean().round(3),
        pl.col("stored_na").mean().round(3), pl.col("candidate_na").mean().round(3),
        pl.col("live_baseline_same_as_stored").count().alias("n_live"),
        pl.col("live_baseline_same_as_stored").cast(pl.Boolean).mean().round(3),
        pl.col("live_baseline_same_as_candidate").cast(pl.Boolean).mean().round(3),
    ]
    sheets = {
        "accuracy_by_target": accuracy_summary(accuracy, "target"),
        "accuracy_by_size": accuracy_summary(accuracy, "band"),
        "models": models.transpose(include_header=True, header_name="metric", column_names="model"),
        "agreement_by_group": agreement.group_by("comparable").agg(means).sort("comparable"),
        "agreement_by_fact": agreement.group_by("fact", "comparable").agg(means).sort("fact", "comparable"),
    }
    details = {
        "accuracy_detail": accuracy,
        "accuracy_disagreements": accuracy.filter(pl.col("stored_correct") != pl.col("candidate_correct")),
        "agreement_disagreements": agreement.filter(~pl.col("same")),
        "agreement_detail": agreement,
        "runs": pl.DataFrame([r.model_dump() for r in results], infer_schema_length=None),
    }
    with xlsxwriter.Workbook(
        str(directory / WORKBOOK_FILE),
        {"strings_to_formulas": False, "strings_to_urls": False, "nan_inf_to_errors": True},
    ) as workbook:
        for name, frame in (sheets | details).items():
            _write_sheet(workbook, name, frame)
    with pl.Config(
        tbl_formatting="ASCII_MARKDOWN", tbl_hide_dataframe_shape=True, tbl_hide_column_data_types=True,
        tbl_rows=-1, tbl_cols=-1, tbl_width_chars=400, fmt_str_lengths=80,
    ):
        text = "\n\n".join(f"## {name}\n\n{frame}" for name, frame in sheets.items())
    (directory / SUMMARY_FILE).write_text(text + "\n", encoding="utf-8")
    logger.info("Wrote %s and %s to %s", WORKBOOK_FILE, SUMMARY_FILE, directory)
