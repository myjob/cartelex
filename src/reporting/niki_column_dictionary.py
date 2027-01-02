"""Column dictionary of the Niki report: where each value comes from and how.

One entry per column of the main sheet. :func:`build_column_dictionary` fails
on a column without an entry, so the sheet cannot drift from the report.
"""

import polars as pl
from pydantic import BaseModel, Field

_FACTS = "Facts report, sheet 'Facts (json)', fact "
_NO_FACT = "Blank when the decision has no such fact."
_TOTALS_BLANK = ("Blank when the fact is empty (can mean 'not found'), an amount is unreadable or "
                 "currencies are mixed; see fines_note. 'No fine imposed' gives 0.")


class ColumnDoc(BaseModel):
    """Description of one report column."""

    source: str = Field(description="Where the value comes from.")
    function: str = Field(description="What was applied to it.")
    assumption: str = Field(default="", description="What is taken for granted.")
    edge_cases: str = Field(default="", description="What happens to unusual input.")


def _doc(source: str, function: str, assumption: str = "", edge_cases: str = "") -> ColumnDoc:
    """Build a :class:`ColumnDoc` from positional texts."""
    return ColumnDoc(source=source, function=function, assumption=assumption, edge_cases=edge_cases)


CLEAN_DOCS: dict[str, ColumnDoc] = {
    "companies_investigated_clean": _doc(
        _FACTS + "companies_investigated", "Company names joined with '; ', order kept.",
        "Every listed name is a company; the fact also lists associations and public bodies.",
        "Exact duplicates dropped; spelling variants stay. A ';' inside a name becomes ','. " + _NO_FACT),
    "number_undertaking_clean": _doc(
        _FACTS + "number_undertaking", "The number only.",
        "Undertakings are counted, so it can be lower than the number of company names.", _NO_FACT),
    "recitals_max_clean": _doc(
        _FACTS + "recitals_max, field recitals_max", "Highest number of the recital numbering chain.",
        "Recitals are numbered without a restart, so the last number is their count. Compared with the "
        "hand count Points in 521 decisions: equal in 383 (recitals_found: 47).",
        "Blank when no reliable chain was found (recitals_status 'undetermined')."),
    "recitals_found_clean": _doc(
        _FACTS + "recitals_max, field recitals_found", "How many numbers of the chain were detected.",
        "Lower than the maximum when OCR lost numbers; not the better count in general.",
        "Filled even when the maximum is undetermined."),
    "recitals_status": _doc(
        _FACTS + "recitals_max, field status", "Copied.",
        "confident: use as is; doubtful: check; undetermined: no value.", _NO_FACT),
    "law_article_operative_clean": _doc(
        _FACTS + "law_article_operative", "Article number(s) without the word 'Article'.",
        "Numbers as cited in the decision: 85/86, 81/82 and 101/102 are the same rules under "
        "successive treaties. The human column Article uses its own numbering.",
        "Several articles are joined with '; '. Stored as text. Blank when none was found."),
    "company_recidivism_clean": _doc(
        _FACTS + "company_recidivism", "Companies whose recidivism is True, joined with '; '.",
        "Based on what the decision text says about earlier infringements.",
        "Blank means no company is marked True; False and NA are not told apart."),
    "min_fine": _doc(
        _FACTS + "fines", "Smallest amount above 0.",
        "First stated currency only; no conversion.", _TOTALS_BLANK + " No minimum when all are 0."),
    "max_fine": _doc(
        _FACTS + "fines", "Largest amount.", "First stated currency only; no conversion.", _TOTALS_BLANK),
    "sum_fines_all_rows": _doc(
        _FACTS + "fines", "Amounts of all company rows added.",
        "Each row is a separate fine. Too high when companies are jointly liable for one fine.",
        _TOTALS_BLANK),
    "sum_fines_distinct": _doc(
        _FACTS + "fines", "Each different amount added once.",
        "A repeated amount is one joint fine. Too low when companies got equal, separate fines.",
        _TOTALS_BLANK),
    "fines_sums_differ": _doc(
        "sum_fines_all_rows, sum_fines_distinct", "TRUE when the two sums are not equal.",
        "TRUE: an amount repeats; read the decision to choose the right sum.", "Blank without sums."),
    "fines_currency": _doc(
        _FACTS + "fines", "Currency code of the amounts (UA = units of account).",
        "Rows without a currency take the one the other rows state.",
        "'unknown' when no row states one."),
    "fines_note": _doc(
        _FACTS + "fines", "Generated remark.", "",
        "Names excluded per-day or percentage penalties, unreadable amounts, mixed or missing currencies, "
        "and amounts below 1000, where 'million' was probably lost (never scaled)."),
}

DIAGNOSTIC_DOCS: dict[str, ColumnDoc] = {
    "loader_row": _doc("Manifest", "Row position, starting at 1.", "Numbered as the downloader reads it."),
    "decision_id": _doc(
        "Download audit, decision registry, merge ledger", "Manifest row resolved to its current decision.",
        "Key of the facts and of the human sheet's celex column.", "Blank when no decision was found."),
    "audit_decision_id": _doc("Download audit", "Decision id recorded at the row's newest download."),
    "merged_into": _doc(
        "Merge ledger or document registry", "Decision the audited one was merged into.",
        edge_cases="Blank when not merged."),
    "rows_sharing_decision": _doc(
        "Computed", "Number of manifest rows with the same decision_id.",
        edge_cases="Above 1 the values repeat: adding up a column counts the decision several times."),
    "report_status": _doc("Computed", "'processed' when the facts report holds the decision."),
    "reason_code": _doc("Computed", "First pipeline stage that failed."),
    "reason": _doc("Computed", "Explanation of reason_code."),
}

# Human sheet columns reported under another header.
HUMAN_ALIASES: dict[str, str] = {"Member_State_AG": "Member"}

CONDUCT_FLAG_COLUMNS: tuple[str, ...] = (
    "Horizontal", "Vertical", "Licensing", "JV", "Dominance", "Member_State_AG", "Procedural",
)
_CONDUCT_FLAG = ("Hand-entered: 1 = true, 0 = false. Several flags can be 1; 'Nature of Conduct' holds one "
                 "value at most.")
_FINE_UNIT = "As entered; currency not stated in the sheet."
_HUMAN_NOTES: dict[str, str] = {
    "Points": "Hand count of the recitals; compare with recitals_max_clean.",
    "Minimum Fine": _FINE_UNIT + " Compare with min_fine; 0 is possible here.",
    "Maximum Fine": _FINE_UNIT + " Compare with max_fine.",
    "Fines": _FINE_UNIT + " Compare with the two sum_fines columns.",
    "nace_code": "Kept as text so that zeros survive.",
    "nace": "Kept as text so that zeros survive.",
    **dict.fromkeys(CONDUCT_FLAG_COLUMNS, _CONDUCT_FLAG),
}


def human_doc(original: str, reported: str) -> ColumnDoc:
    """Describe a column copied from the human sheet.

    Args:
        original: Column name in the human sheet.
        reported: Column name in the report.

    Returns:
        The description.
    """
    if original == reported:
        renamed = ""
    elif HUMAN_ALIASES.get(original) == reported:
        renamed = f" Renamed from '{original}'."
    else:
        renamed = f" Renamed from '{original}': Excel does not accept two headers that differ only in case."
    return ColumnDoc(
        source=f"Human case sheet, column '{original}'",
        function="Copied; joined on decision_id = celex." + renamed,
        assumption=_HUMAN_NOTES.get(original, "Hand-entered value, not checked."),
        edge_cases="Blank when the decision is not in the sheet, or the cell is empty or only an ellipsis. "
                   "A column with any non-numeric cell (such as '81, 82') stays text as a whole.")


def build_column_dictionary(groups: dict[str, list[str]], human_names: dict[str, str],
                            questions: dict[str, str]) -> pl.DataFrame:
    """Describe every column of the main sheet.

    Args:
        groups: Column names per group (manifest, diagnostic, clean, human,
            raw fact), in sheet order.
        human_names: Reported to original name of the human columns.
        questions: Extraction question per fact name.

    Returns:
        Frame with column, group, source, function, assumption and edge_cases.

    Raises:
        KeyError: If a clean, diagnostic or human column has no description.
    """
    def describe(group: str, name: str) -> ColumnDoc:
        """Return the description of one column."""
        match group:
            case "manifest":
                return _doc("Manifest filtered_final_manifest.xlsx", "Copied.",
                            "Download list of the decisions, one row per case entry.")
            case "diagnostic":
                return DIAGNOSTIC_DOCS[name]
            case "clean":
                return CLEAN_DOCS[name]
            case "human":
                return human_doc(human_names[name], name)
            case "raw fact":
                fact = name if name in questions else name.removesuffix("_fact")
                question = " ".join((questions.get(fact) or "").split())
                return _doc(f"Facts report, sheet 'Facts (markdown)', fact {fact}",
                            f"Extraction question: {question}" if question
                            else "Copied; no extraction question is recorded for this fact.",
                            "Newest stored value, uncleaned.",
                            "'NA' means the extraction found no value; blank means the fact was not stored.")
        raise KeyError(group)

    return pl.DataFrame([
        {"column": name, "group": group, **describe(group, name).model_dump()}
        for group, names in groups.items() for name in names])
