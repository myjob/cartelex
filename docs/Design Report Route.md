# Design: Report Route

The report route says **how a matter reached the Commission**, not what the Commission decided.
This document describes how the route is extracted from the decisions, how it is combined into one
label, and how that label is reconciled with two human sources: Niki's case sheet and the
Russo-Schinkel book.

Status: 2026-12-31. Issue 409. All figures were measured on the database on that day.

| Topic | Document |
|---|---|
| Definitions of the four routes, with legal basis and examples | [report_route](report_route.md) |
| Design and plan of the facts | [design](claude/plans/2026-12-30-report-route-design.md), [plan](claude/plans/2026-12-30-report-route-plan.md) |
| Design of the three-source comparison | [diff design](claude/plans/2026-12-30-report-route-diff-design.md) |
| Book ingestion | [Design Book](<Design Book.md>) |
| General fact-to-book check (not used here, see 5.6) | [Design Fact 2 Book Reconcilation](<Design Fact 2 Book Reconcilation.md>) |

## 1. Summary

- Five facts are stored for the corpus: four route facts read by the LLM, and `report_route`, which
  a rule derives from them.
- `report_route` is stored for all 787 decisions; 734 name a route, 53 are `NA`.
- It equals the sheet in 441 of 599 comparable decisions (73.6%). In a further 68 the routes overlap.
- It gives a route for 168 of the 188 decisions that have no label in the sheet.
- The largest open question is one of definition, not extraction: does a complaint about a notified
  agreement make the route mixed? It accounts for 48 of the 158 decisions that differ from the sheet.
- None of the three sources is treated as the truth. A person judges the differences.

## 2. Overview

```mermaid
flowchart TD
    D[Decision text] --> N[report_route_notification]
    D --> C[report_route_complaint]
    D --> O[report_route_commission]
    LA[leniency_applicants] -- not NA --> L[report_route_leniency]
    D --> L
    N & C & O & L --> R[combine_routes<br/>rule, no LLM]
    R --> F[(report_route)]
    F --> K[report_route_check<br/>score against the sheet]
    S[Niki's case sheet<br/>Report Route] --> K
    F --> X[report_route_diff<br/>three-source comparison]
    N & C & O & L -- evidence --> X
    S --> X
    B[Book<br/>Report route: line] --> X
    X --> W[Excel workbook<br/>for review]
```

| Component | File |
|---|---|
| Fact definitions | `config_main/FACT_EXTRACTOR.yaml`, block "report route" |
| Combination rule | `src/pipelines/legal/report_route.py` |
| Pipeline `report_route` | `ReportRouteModule` in `src/pipelines/agent_dspy/universal_modules.py` |
| Score against the sheet | `src/tools/report_route_check.py` |
| Three-source comparison | `src/tools/report_route_diff.py` |
| Sheet reader | `read_human_sheet` in `src/reporting/report_niki_celex_facts.py` |

## 3. Facts

### 3.1 Extraction

| Fact | Fields | Question |
|---|---|---|
| `report_route_notification` | `notifying_party, date` | Did the parties notify their agreement, practice or concentration? |
| `report_route_complaint` | `complainant, date` | Did a third party complain to the Commission about this case? |
| `report_route_commission` | `basis, date` | Did the Commission open the case on its own initiative? |
| `report_route_leniency` | `applicant, date, triggered_case` | Who applied first, and did that come before the first investigative step? |
| `report_route` | one label | Derived from the four facts above |

The four route facts use the `universal` pipeline. Points to know:

- **Exclusions in the prompts.** Not a notification: the notification of the decision to its
  addressees or of a statement of objections. Not a complaint: one made to national bodies, or a
  cartel member's report. Not own initiative: the formal opening of proceedings, unless the text
  calls it that.
- **Leniency gate.** `leniency_applicants` is a predecessor of `report_route_leniency`. If it is
  `NA`, the question is skipped, so this fact exists for only 139 decisions. When designed, the gate
  let through 62 of the 64 decisions the sheet labels `Leniency`.
- **No `section_scope`.** The wording is spread over the sections, and a scope would switch off
  whole-document reading of shorter decisions.
- **No examples from the book in the prompts**, so that the comparison with the book stays fair.

### 3.2 Combination rule

`combine_routes` applies these rules:

| Route | Counts when |
|---|---|
| `Notification` | a notification was found |
| `Complaint` | a complaint was found |
| `Leniency` | `triggered_case` is `yes`; later cooperation is not an origin |
| `Commission` | the `basis` says "own initiative", "own motion" or "ex officio"; **or** an own step was found and no other route counts |

Several routes are joined with `;` in the order `Notification;Complaint;Commission;Leniency`.
Without any route the label is `NA`; it never defaults to `Commission`.

`ReportRouteModule` reads the stored facts and records each route that holds a value as
`derived_from` lineage. It raises an error if the notification, complaint or commission fact was
never extracted, because `NA` would then look like a finding. A stored leniency row is ignored if
`leniency_applicants` is now empty.

The four facts are `context_facts` of `report_route`, not predecessors: `NA` is the normal answer
for most routes, and an `NA` predecessor would skip the derived fact.

### 3.3 Why a rule and not the LLM

Both trials used the same 40 labelled decisions.

| Version | Equal to the sheet |
|---|---|
| Combination by LLM (`fact_context`) | 19 of 40 |
| The same stored facts, combined by rule | 27 of 40 |
| Rule, with revised route questions | 30 of 40 |

The LLM dropped routes that had already been found.

## 4. Reconciliation with the human sheet

Source: column `Report Route` of the workbook in `settings.REPORT_NIKI_HUMAN_XLSX_PATH`. It holds
737 decisions, 600 of them with a label. The sheet gives **no reason** for a label; only the
investigation date (`inv_year`, `inv_month`, `inv_day`) and the `Leniency` flag bear on it.

`report_route_check` compares sets of routes, so order and spacing do not matter. "Equal" means
exactly the same set. A decision without a stored fact counts as missing, not as wrong.

### 4.1 Result

599 decisions compared, **441 equal (73.6%)**. One labelled decision has no facts
(`CELEX-32002D0758`). Without the 40 trial decisions, on which the prompts were tuned, the result is
411 of 559 (73.5%), so there is no sign of overfitting to the trial.

| Relation of the two labels | Decisions |
|---|---|
| Equal | 441 |
| Overlapping | 68 |
| No common route | 57 |
| Fact is `NA` | 33 |

Per route, taking the sheet as reference:

| Route | Both | Fact only | Sheet only | Share of fact labels confirmed | Share of sheet labels found |
|---|---|---|---|---|---|
| Notification | 268 | 39 | 27 | 87% | 91% |
| Complaint | 101 | 73 | 11 | 58% | 90% |
| Commission | 98 | 14 | 43 | 88% | 70% |
| Leniency | 51 | 4 | 13 | 93% | 80% |

These are agreement rates, not accuracy: the sheet can be wrong or follow another definition.

### 4.2 Where they differ

The most frequent of the 158 differing pairs:

| Sheet | Fact | Decisions |
|---|---|---|
| `Notification` | `Notification;Complaint` | 34 |
| `Notification` | `NA` | 18 |
| `Commission` | `Complaint` | 16 |
| `Complaint` | `Notification;Complaint` | 14 |
| `Commission` | `Notification` | 9 |
| `Commission` | `NA` | 8 |
| `Notification` | `Complaint` | 7 |
| `Commission` | `Notification;Complaint` | 6 |
| `Leniency` | `Commission` | 6 |

- **Mixed routes.** The sheet names two routes in only 13 decisions. The facts name several far more
  often, because the complaint question counts a complaint made before or after a notification.
  This explains 48 differences (34 + 14) and much of the low figure for `Complaint`.
- **`Commission` against `Complaint`.** Either a complaint preceded the Commission's own step, or
  the sheet follows the formal opening of proceedings. Each case needs a look at the evidence.

### 4.3 Decisions without a label

188 decisions with facts have no label to compare: 137 are in the sheet without a label, 51 are not
in the sheet. The facts name a route for 168 of them, mostly `Commission` (74), `Leniency` (52) and
`Complaint` (29). These are proposals to fill the gaps. They have not been checked by a person.

## 5. Reconciliation with the book

The landmark cases in the book carry a line such as `Report route: Notification for exemption
submitted to the Commission on 2 March 1973 by ...`. Unlike the sheet, the book gives a sentence,
often with a date and a name.

### 5.1 Reading the book

`parse_book_entry` reads the sentence up to the next header field and derives the routes from words:

| Route | Words |
|---|---|
| `Notification` | notified, notification(s), application for negative clearance or exemption |
| `Complaint` | complaint(s) |
| `Commission` | own initiative, Commission initiative |
| `Leniency` | leniency |

A sentence with none of these words gets no route. Example: "Submissions filed" (Chiquita).

### 5.2 Finding the decision

In this order; an uncertain entry is listed, never guessed:

1. A hand-checked correction in `_BOOK_CORRECTIONS`, keyed by the route sentence.
2. The decision number in the text before the route line. The section heading is used only if that
   text names neither a decision nor a case, since a chunk can sit under the heading of the
   preceding case.
3. The five-digit case number, if it leads to exactly one decision. If the book states a decision
   number, a CELEX id with another number is refused: Tetra Pak I and II share case 31.043.

A suffix in a stored case id (`IV/37792-1`) is not part of the case number.

| Correction | Reason |
|---|---|
| De Laval-Stork (I), `CELEX-31977D0543` | The heading with the decision number is in the preceding chunk |
| Continental Can, `CELEX-31972D0021` | The book prints 72/71/EEC; case IV/26.811 is decision 72/21/EEC |

### 5.3 Coverage

The book has 76 route entries; 62 are matched. The other 14 are listed in the tab
`Book not matched` and have no counterpart in our data: 13 merger cases, and the decision
97/114/EC addressed to Ireland (Telecom Eireann).

### 5.4 Result

All 62 matched decisions also have a fact and a sheet label.

| Pair | Equal | Overlapping | No common route | One names no route |
|---|---|---|---|---|
| Fact and book | 54 | 5 | 0 | 3 |
| Book and sheet | 54 | 4 | 3 | 1 |

The facts and the book never name entirely different routes. The landmark cases are few and well
documented, so this does not carry over to the whole corpus.

### 5.5 All three sources

49 of the 62 agree. The other 13:

| Decision | Case | Fact | Book | Sheet |
|---|---|---|---|---|
| `37792_4177_3` | Microsoft | Complaint;Commission | Complaint;Commission | Complaint |
| `38784_311_12` | Wanadoo España / Telefónica | Complaint | Complaint | Leniency (flag is 0) |
| `CELEX-31988D0501` | Tetra Pak I | Complaint | Complaint | Notification |
| `CELEX-31992D0204` | Dutch Building Cartel | Notification | Notification | Complaint |
| `CELEX-31998D0531` | Van den Bergh Foods | Notification;Complaint | Notification;Complaint | Notification |
| `CELEX-31975D0570` | Bronbemaling | Notification;Complaint | Notification | Notification |
| `CELEX-31976D0159` | SABA (I) | Notification;Complaint | Notification | Notification |
| `CELEX-31989D0113` | Decca Navigator System | Notification;Complaint | Complaint | Complaint |
| `CELEX-31978D0155` | BMW Belgium | Notification;Complaint | Complaint | Complaint;Commission |
| `CELEX-31980D0182` | Floral | Notification | Notification;Commission | Commission |
| `CELEX-31973D0109` | European Sugar Industry | NA | Commission | Commission |
| `CELEX-31990D0016` | Express delivery, Netherlands | NA | Commission | Commission |
| `CELEX-31976D0353` | Chiquita | Complaint | no route | Complaint |

In the first five rows the fact and the book agree against the sheet, so these sheet labels are worth
checking first. In the two `NA` rows both human sources name `Commission`, which points to a gap in
the extraction.

### 5.6 Relation to the general book check

The LLM check `Main_cross_check_facts_vs_book` gives one verdict per fact and does not know the sheet.
It has no results for the route facts, and `human_index_recon` does not hold this column either.
The route comparison is separate: rules only, read-only, and it stores nothing in the database.

## 6. The comparison workbook

`report_route_diff` lists every decision for which at least two sources have an entry and one of them
names a route.

| Tab | Content | Decisions |
|---|---|---|
| `Differences` | Two sources name different sets of routes | 125 |
| `Route not found` | The named routes agree, but a source has an entry without a route | 34 |
| `Agreements` | All sources with an entry agree | 440 |
| `Book not matched` | Book entries without a decision; **not** a disagreement | 14 |

- **Evidence.** Fact: the rows of the route facts with an excerpt of each cited passage. Book: the
  sentence and its section. Sheet: the investigation date and the `Leniency` flag.
- **Colours** in a row of `Differences` group the sources that name the same routes. They do not say
  who is right.
- **Hints** are neutral: a route named by one source only, a date shared by sources, a sheet route
  that contradicts the sheet's own flag, or a book sentence that cites the opening of proceedings
  (which can follow another origin).
- **Reviewer note** is an empty column. Notes live only in the file: a new run writes a new workbook
  and does not carry them over.

Current file: `reports/report_route_diff_20261231.xlsx`. It replaces the version of 20261230, which
missed the book entries of Microsoft, De Laval-Stork and Continental Can.

## 7. How to run

From the repo root.

```bash
# 1. Extract. Name all five facts: context_facts are not pulled in by a selection.
.venv/bin/python -m batch.Main_ingest_generic_facts \
  --celex-list-file reports/<ids>.txt \
  --select-facts report_route_notification,report_route_complaint,report_route_commission,report_route_leniency,report_route

# 2. Score against the sheet
.venv/bin/python -m tools.report_route_check --celex-list-file reports/<ids>.txt --csv reports/<mismatches>.csv

# 3. Compare the three sources
.venv/bin/python -m tools.report_route_diff --out reports/<name>.xlsx
```

`report_route_check --sample-to <file>` draws a repeatable sample: up to eight decisions per single
route and eight mixed ones. `report_route` itself is recombined on every run without an LLM call.

All five facts have `run_state_active: false` in the catalogue.

| Tests | Covers |
|---|---|
| `src/pipelines/legal/tests/test_report_route.py` | Combination rule |
| `src/pipelines/agent_dspy/tests/test_report_route_module.py` | Pipeline module, missing inputs, lineage |
| `src/batch/tests/test_fact_extractor_yaml_integrity.py` | Catalogue entries and their order |
| `src/tools/tests/test_report_route_check.py` | Sampling and scoring |
| `src/tools/tests/test_report_route_diff.py` | Book parsing and matching, comparison, workbook |

## 8. Open points

1. **Decide on mixed routes**: does a complaint about a notified agreement count as a second route?
   If not, the rule needs an order of events, which the stored dates support only in part.
2. **Review the 125 differences**, starting with the five cases in 5.5 where fact and book agree
   against the sheet.
3. **Gaps in the extraction**: 33 labelled decisions are `NA`, 18 of them notifications. Known
   example: `CELEX-31972D0022` ("registration effected with the Commission").
4. **Opening of proceedings** is still returned as own initiative now and then
   (`CELEX-32003D0437`, `CELEX-31989D0113`).
5. **Verification**: the evidence verifier has no strategy for the notification, complaint and
   commission facts. All route facts are `unverified`.
6. **Reviewer decisions are not stored.** If they should survive a new run, they need a table;
   this was left out on purpose for the first version.

## 9. History

| Date | Step |
|---|---|
| 2026-12-30 | Definitions, design, first trial (19 of 40), change to the rule, second trial (30 of 40) |
| 2026-12-30 | Run over the corpus, 787 decisions |
| 2026-12-30 | Three-source comparison, first workbook |
| 2026-12-31 | Case number suffix fixed, two book corrections; 62 instead of 59 book entries matched |
