# v0.2.5 — Whole tables, HTML sources and a build without LangChain

**Period:** 2026-12-31 (v0.2.4) to 2027-01-02
**Scope:** 12 commits, 140 files changed (+13.7k / -1.0k lines, of which about 8.3k are report and benchmark exports)

v0.2.4 added the report route and the least-privilege database roles. This
release works on the input side. Tables are no longer cut in the middle when
a decision is chunked, decisions without a PDF are read from their EUR-Lex
HTML version, and the `fines` extraction always sees the article that imposes
the fines. LangChain is gone, and two packages with critical security alerts
are updated or removed. Docker images no longer contain your `.env` file:
**do not push or share a backend image built with an earlier version.**

---

## Highlights

- **Secrets stay out of the images**: `config_main/.env` used to be copied
  into every locally built backend image. It is now excluded, and Docker
  Compose passes it at run time.
- **8 critical Dependabot alerts fixed**: `pyarrow` moves to 26.0.1, and
  `orjson`, which has no fixed release, is removed
- **LangChain replaced by in-house code**, which removes 17 packages from the
  lock files. Chunks were identical on all 1,846 Markdown files.
- **Tables stay whole**: a table that fits in a chunk is never cut. A larger
  one is cut between rows, with the header row repeated.
- **`fines` always gets the operative article**, even when the search ranks it
  out
- **HTML fallback**: a decision without any PDF uses its EUR-Lex HTML version
- **Ingestion container**: the batch programs can run from Docker Compose

---

## New features

### Download, conversion and chunking

- **HTML sources**: the downloader picks the EUR-Lex HTML version when a
  decision has no PDF, by the same language rules. It never replaces a PDF.
  `Main_convert_pdf_markdown` converts it in-process, so a queue of HTML files
  alone needs no MinerU server. Two decisions were added this way:
  CELEX-31997D0114 and CELEX-31985D0276. See
  [Design Downloader](docs/Design%20Downloader.md).
- **Table-aware chunking** (`pipelines/utils/markdown_tables.py`) for pipe and
  HTML tables. Before, 554 of 1,642 measured tables were cut across chunks and
  the later parts lost their column headers. Translation also cuts only
  between rows, but does not repeat the header, because its chunks are joined
  again. See [Design Mineru PDF 2 MD](docs/Design%20Mineru%20PDF%202%20MD.md).
- **Page stamps are no longer headings**: a heading that repeats at least 10
  times across most of a document, such as `RESTREINT UE`, becomes plain text.
  This changes 3 of 788 decisions.

### Facts

| Fact | Pipeline | What it does |
|---|---|---|
| `fines` | `fines` | The operative chunks that impose the fines are added when the search left them out. This changes the prompt of 8 of 284 fining decisions. |
| `case_title` | unchanged | The prompt no longer contains examples, which had been copied into 14 decisions. A title or case number that is not in the first chunk is stored as `NA`. |
| `OECD_sub_sector_manufacturing` | `fact_context` | One of five manufacturing sub-sectors, asked only when `OECD_sector` is manufacturing. Ships with `run_state_active: false` and is not yet extracted. |

### Docker

- **`celex-facts-ingestion`**: runs the `batch.Main_*` programs as a container
  that exits when done. It needs linux/amd64 with an NVIDIA GPU and has its own
  Compose profile, so `docker compose up` does not start it:
  `docker compose run --rm celex-facts-ingestion batch.Main_Main_Pipeline --dry-run`
- **Open WebUI** is pinned in `Dockerfile-celex-facts-webui` and moves from
  v0.11.1 to v0.14.3
- **Links in chat answers work from other computers**: the backend looks up
  the host's LAN address at each start instead of using `localhost`. Set
  `OI_DSPY_PUBLIC_HOST` behind a reverse proxy or on Docker Desktop.

### Reporting and tools

- **The Niki report is now published** in `reports/`, next to the standard and
  eddy reports. It also shows the seven conduct flags of the case sheet,
  because `Nature of Conduct` is empty for decisions with several natures.
- **`batch.Main_benchmark_llm`** compares a candidate LLM with the stored
  facts, without writing to the database. First result:
  `qwen4-opencode:128k` is as accurate as `qwen3-coder:30b` (81.2% and 80.3%
  agreement with the human index, no significant difference) and repeats its
  own answer more often (96.7% against 86.0%). The default model is unchanged.

---

## Fixes

- `fines` re-extracted for 38344_5856_3 and 39092_7226_4, which held
  percentages or companies without amounts
- `case_title` and `case_summary` re-extracted for the decisions with copied
  titles. The NACE codes were redone as well and changed in four of them.
- The duplicate decision CELEX-32002D0758(01) is removed
- DeepSeek ignored the output limit under the name DSPy 3.5 uses; it now also
  receives `max_tokens`
- The translator recognises connection errors that DSPy wraps in its own type

---

## Breaking changes

- **Docker Compose needs `config_main/.env`**. The backend and ingestion
  services read `DEEPSEEK_API_KEY` and `opencorporates_api_token` from it
  through `env_file`. Values under `environment:` still win.
- **DSPy 3.5** (`dspy[litellm]>=3.5.1,<3.6`): `max_retries` is rejected, use
  `num_retries`. The project sets the former prompt format explicitly. Your
  own scripts should use `create_lm` and `dspy.ChatAdapter()` to match it.
- **LangChain is no longer installed**. `CelexPGVector` only writes; its
  search, filter and async methods are gone. Use `HybridSearch` to query.

## Upgrade notes

1. **Back up the `open-webui` volume** before you start the new version. It
   migrates its database, and v0.11.1 cannot read it afterwards.
2. **Reinstall the dependencies** from the lock file you use, best into a
   fresh `.venv`, so that the removed packages are really gone.
3. **Rebuild the images** with
   `docker compose up -d --no-deps --build celex-facts-backend-oi_dspy open-webui`.
4. **Delete old backend images**, which contain `config_main/.env`. If one was
   ever pushed or shared, replace the keys and passwords in that file.
5. **For the ingestion container**, create `logs/ingestion` first, owned by
   uid 1000. Otherwise Docker creates it as root.

There are no database migrations, and the stored corpus does not have to be
chunked or embedded again.

New settings, all with defaults: `DOWNLOAD_CELLAR_ACCEPT_HTML`,
`FINE_ARTICLE_REGEX`, `FINE_AMOUNT_REGEX`, `FINE_ARTICLE_WINDOW`, and
`OI_DSPY_PUBLIC_HOST` for Docker Compose.

## Known limitations

- The table rules apply to newly ingested decisions. 220 of the 788 stored
  decisions still have at least one cut table; two pilots showed no measurable
  gain in the extracted facts from chunking them again (#297).
- In the two re-extracted `fines` decisions some amounts are assigned to the
  wrong company, mostly where the PDF table is garbled. Their `case_summary`
  still says that there are no fines.
- The HTML source of CELEX-31997D0114 lacks one table. The gap is marked in
  the Markdown.
- `case_commissioner` can still hold a filler, a title or a name that is not
  in the text (#394)
- The limitations of `report_route` listed under v0.2.4 are still open

---

# v0.2.4 — Report route, least-privilege database roles and explicit no-fine values

**Period:** 2026-12-02 (v0.2.3) to 2026-12-31
**Scope:** 34 commits, 127 files changed (+27.1k / -1.4k lines, of which about 18k are report exports)

v0.2.3 rewrote the legal assessment period. This release answers a new
question, how a case reached the Commission, with five `report_route` facts.
It also fills two facts that were often empty: `fines` now says explicitly
when no fine was imposed, and `case_commissioner` is read from the signature
block. The chat backend no longer runs planner-written SQL as a superuser. It
uses its own read-only login, **which must be set up before you upgrade**.
The fact catalogue `FACT_EXTRACTOR.yaml` has a new, grouped layout.

---

## Highlights

- **`report_route`** (#409): notification, complaint, Commission initiative or
  leniency. Four facts are read by the LLM and a rule combines them. Stored
  for 787 decisions; 734 name a route.
- **Least-privilege database roles** (#337): the application runs as
  `celex_user`, and the `kb_sql` chat tool as the read-only `celex_qa_ro`
- **Explicit no-fine value** (#160): empty `fines` values fell from 418 to 45
  of 786 decisions
- **`case_commissioner` from the signature block** (#376): empty values fell
  from 271 to 90 of 787 decisions
- **LLM timeouts are retried at the end of a batch** (#225), so a short server
  stall no longer costs a case
- **New analysis workbook**: `report_niki_celex_facts` puts clean, typed fact
  columns next to a hand-maintained case sheet

---

## New features

### Facts

| Fact | Pipeline | What it does |
|---|---|---|
| `report_route_notification`, `report_route_complaint`, `report_route_commission`, `report_route_leniency` | `universal` | One question per route, each with a date and the party or basis. The leniency question is skipped when `leniency_applicants` is `NA`. |
| `report_route` | `report_route` (`pipelines/legal/report_route.py`, `ReportRouteModule`) | Combines the four facts by rule, without an LLM call. Several routes are joined with `;`. `NA` when no route was found; it never defaults to `Commission`. |
| `authorities_involved` | `enumeration` | Public authorities named in the decision, with level and country. Replaces `authorities_canoncial`. Defined, but not yet extracted for the corpus (#408). |
| `fines` | `fines` (was `universal`) | Adds an explicit `no_fine_imposed` value with its basis: `no_infringement` or `no_fine_wording`. An empty value now means "not found". |
| `case_commissioner` | `signature_block` (was `universal`) | Reads the chunks that contain "For the Commission", latest first |
| `companies_country` | `fact_context` | Uses `companies_address` as evidence. The question no longer allows guessing the country from the legal form (#405). |

- The five route facts and `authorities_involved` ship with
  `run_state_active: false`. For the route, name all five facts in
  `--select-facts`.
- `context_facts` are now optional inputs in `FactContextModule`: they enrich
  the prompt and are recorded as `derived_from` lineage, but never gate the
  fact.
- `report_route` equals the case sheet in 441 of 599 comparable decisions
  (73.6%); in 68 more the routes overlap. Definitions and results:
  [report_route](docs/report_route.md),
  [Design Report Route](docs/Design%20Report%20Route.md).

### Reporting and tools

- **`reporting.report_niki_celex_facts`**: built on the finished eddy
  workbook, without a database. It adds clean columns (company names, recital
  counts, fine totals, currency), the columns of the case sheet and a column
  dictionary. Fine totals come in two versions, with a flag where they
  differ, because jointly liable companies repeat the same amount.
- **`tools.report_route_check`** scores the route against the case sheet.
  **`tools.report_route_diff`** compares decision, book and sheet, with the
  evidence for each.
- **`scripts/report_upd.sh`** now builds all three workbooks from one snapshot
- **`scripts/pg_dump.sh`** uploads the backup with `rclone` (`GDRIVE_DEST`)
  and checks the remote before the dump starts. If the upload fails, the local
  backup is kept and the script exits 1.
- **`scripts/release_cartelex.sh`** also publishes the newest book-versus-facts
  export

### Batch and logging

- `BatchJobRunner` re-runs cases that failed only on an LLM timeout, one by
  one after the main loop (`LLM_TIMEOUT_RETRY_PASSES`, default 1, 0 disables).
  It skips the retry when the server looks hung. Exit codes reflect the
  outcome after the retry.
- Every line of a multi-line log message now carries the timestamp and level,
  so `logs/application.log` can be searched with `grep`

---

## Fixes

### Security (#337)
- `kb_sql` limits are enforced by the database: `SELECT` on the facts and
  three graph views only, read-only, 15 s timeout. The keyword blocklist is
  gone; it could be bypassed and rejected harmless literals such as
  `'%grant%'`.
- Results above `KB_SQL_MAX_ROWS` (500) are cut in the database, and the
  answer says that the list is incomplete
- Schemas and tables belong to `celex_owner`, a role without a login. The
  obsolete superuser `ai` is dropped.

### Retrieval
- A section-scoped fact falls back to the whole document when the decision has
  no section of that type (#366). 17 of 18 affected values were filled.
- Case-scoped search and fallback citations work again in chat answers. Both
  had failed silently on a removed `keyword=` argument.

### Data
- `companies_country`: 90 of the 92 decisions with a gap now have at least one
  country (#405)
- The QA prompts name `products` instead of the retired `products_name`

---

## Breaking changes

- **`QA_READONLY_DATABASE_URL` is required** by the chat backend, which
  refuses to start without it. Docker Compose needs `CELEX_QA_RO_PASSWORD` in
  `./.env`.
- **Docker Compose logs in as `celex_user`** instead of `celex_facts`.
  `CELEX_DB_PASSWORD` must be the password of that role, or set
  `CELEX_DB_USER`.
- **`FACT_EXTRACTOR.yaml` is now a mapping**: group, then fact name, then
  fields. `target_fact_name` is the key and no longer a field. The former list
  layout, duplicate keys and duplicate fact names are rejected with an error.
- **`fines` can hold a `no_fine_imposed` row**. Queries that treat every
  `fines` row as an amount need a filter.

## Upgrade notes

1. **Create the roles** with `migrate_db_roles_least_privilege.sql`, passing
   `-v celex_user_pwd=...` and `-v celex_qa_ro_pwd=...`, then apply
   `schema_comments.sql`. On a new cluster do this before `pg_restore` (#357).
2. **Transfer the ownership** with `migrate_db_roles_ownership.sql`, with no
   batch running. Then point `DATABASE_URL` at `celex_user` and keep the admin
   login in `ADMIN_DATABASE_URL` for `psql` and migrations. New migrations
   start with `SET ROLE celex_owner;`.
3. **Rebuild the backend** with
   `docker compose up -d --no-deps --build celex-facts-backend-oi_dspy`.
4. **Convert your own copy** of `FACT_EXTRACTOR.yaml` to the grouped layout.
5. **Re-extract** `fines`, `case_commissioner` and `companies_country` to get
   the new values.
6. **Optional:** `migrate_delete_obsolete_facts_20261229.sql` deletes eight
   fact names that no pipeline produces any more. It writes a backup first;
   try it with `-v dry_run=1`.

New settings, all with defaults: `KB_SQL_MAX_ROWS`, `LLM_TIMEOUT_RETRY_PASSES`,
`SIGNATURE_BLOCK_KEYWORD`, `SIGNATURE_BLOCK_MAX_CHUNKS`, `FINE_WORDING_REGEX`,
`FINE_IMPOSED_REGEX`, `FINE_INFRINGEMENT_FACT_NAME`,
`REPORT_NIKI_HUMAN_XLSX_PATH`.

## Known limitations

- `report_route`: it is not decided whether a complaint about a notified
  agreement makes the route mixed; this explains 48 of the 158 differences
  from the sheet. The evidence verifier has no strategy for three of the route
  facts, so `report_route` stays unverified.
- `fines` lost three stored periodic penalties in the re-extraction, and at
  least 27 of the 45 empty values are real misses (#393). For 19 decisions the
  amounts give no total (#402).
- `case_commissioner` can hold a placeholder or an unsupported name when the
  decision has no signature line (#394)
- `celex_user` can still change tables, because several loaders create them at
  runtime (#399)
- The period issues listed under v0.2.3 (start of `legal_assessment_period`,
  end of `cartel_period`) are still open

---

# v0.2.3 — Legal assessment period, period-match check and sampled runs

**Period:** 2026-11-22 (v0.2.2) to 2026-12-02
**Scope:** 10 commits, 41 files changed (+1.8k / -0.2k lines)

v0.2.2 added the `Main_Main_Pipeline` orchestrator and repaired the decision
date. This release builds on that date. It rewrites `legal_assessment_period`
as the window of the Commission's investigation, ending on the adoption date,
and repairs the 91 stored values that had the wrong shape. A new
deterministic fact, `cartel_period_matches_legal_assessment`, flags decisions
whose cartel period starts within a year of the investigation. The
orchestrator gets `--limit N`, so you can try a change on a few decisions
before running it on the whole corpus. The last materialized view is frozen
into a table, so `pg_restore` no longer has to rebuild it.

---

## Highlights

- **`legal_assessment_period` rewritten** (#383, #385, #386): a `fact_context`
  question that asks for the first Commission procedural step and the
  adoption date, stored as one `date_range`. 91 stored facts were repaired in
  place and re-embedded.
- **`cartel_period_matches_legal_assessment`**: a new deterministic fact, with
  no LLM call. First corpus run: 32 `True`, 361 `False`, 394 `NA`.
- **`Main_Main_Pipeline --limit N`**: runs the plan for only the first N
  decisions, through every chapter
- **Sturdier extraction envelope**: when the LLM leaves out the
  `extracted_facts` wrapper, the answer is now wrapped and kept. Before, it
  was rejected and stopped the run.
- **No materialized views left** (#339): `lei2company_canonical_matches_mv` is
  now the frozen table `lei2company_canonical_matches_tbl` (1075 rows)

---

## New features

### Facts

| Fact | Pipeline | What it does |
|---|---|---|
| `legal_assessment_period` | `fact_context` (was `heideltime_cartel_period`) | Start: the earliest Commission procedural step (complaint, notification, leniency application, inspection, first request for information or opening of proceedings). End: `eu_commission_decision_date`. Infringement dates and later court steps are ignored. Output `date_range` (`YYYY-MM-DD : YYYY-MM-DD`, at the precision the text gives). Gated on a non-NA decision date. |
| `cartel_period_matches_legal_assessment` | `period_match` (`pipelines/legal/period_match.py`, `CartelLegalPeriodMatchModule`) | Compares the start dates of `cartel_period` and `legal_assessment_period`. `True` when they are less than `CARTEL_LEGAL_PERIOD_MATCH_MONTHS` (12) apart, `False` when further apart, `NA` when either start is missing. A partial date counts from its first day, as in the SQL view `facts_cartel_legal_period_category_vw`. Both inputs are `context_facts`, so an NA input gives `NA` instead of skipping the fact. Both are recorded as `derived_from` lineage. |

- Both facts ship with `run_state_active: false`. Run them on purpose with
  `--filter-fact` or `--refresh-fact`.
- A first look at the `True` cases
  ([quest cartel period legal assessment match](docs/quest%20cartel%20period%20legal%20assessment%20match.md)):
  the three largest are real overlaps that follow from the case type (a
  notified agreement, an ongoing Article 82 abuse, a public clause). They are
  not cases where the same event was taken twice. On its own, `True` means
  "check the case type", not "extraction error".

### Pipeline orchestration

- **`--limit N`** ([Design Main_Main_Pipeline](docs/Design%20Main_Main_Pipeline.md),
  "Sampling with `--limit N`"): the plan is cut to the first N decision ids,
  in sorted order. The same N decisions run through every chapter, so
  refreshed facts never sit next to stale summaries. Estimates shrink in
  proportion. A limited plan never moves the download baseline. `--limit`
  together with `--resume`, or a value below 1, is a usage error (exit 2).
- The per-step subprocess logs move from `<CELEX_DOCS_DIR>/pipeline_state/logs`
  to the project's gitignored `logs/` folder (`PIPELINE_LOG_DIR`, part of
  #334). The run plans stay under `PIPELINE_STATE_DIR`.

### Reporting and scripts

- **`scripts/report_upd.sh`**: builds the standard and the eddy XLSX reports
  from the same snapshot and copies both into `reports/`. It checks for a new
  workbook rather than trusting the exit code.
- **`scripts/release_cartelex.sh`** publishes only the newest pair of reports
- **`scripts/docker-trim.sh`** (replaces `docker-image-prune.sh`): removes
  the oldest unused images until the total is below 30 GB, with `DRY=1` and a
  `PROTECT` regex
- [Runbook Dev 2 Prod CICD](docs/ci-cd/Runbook%20Dev%202%20Prod%20CICD.md)

---

## Fixes

### Extraction
- `ExtractionResult` now wraps a bare row or a bare row list into
  `extracted_facts` (#383). Run `20261126072506` had stopped on
  38344_5856_3 because the LLM left the wrapper out.
- `join_start_end_pair` (shared with `HeideltimeCartelPeriodResult`) joins
  `start`/`end` or `start_date`/`end_date` keys, including ones nested under
  `period`, into `date_range`
- `_normalize_date_range_rows` maps a row keyed by the fact's own name onto
  `date_range` (#385)

### Data repair (#385, #386)
- 91 `legal_assessment_period` facts rewritten to `[{"date_range": "A : B"}]`
  and re-embedded
- `FactEmbeddingLoaderQwen` now updates `value_txt` when it re-embeds a fact.
  Before, a new vector sat next to stale text.
- The three gated-out `legal_assessment_period` facts (37990_3581_18,
  38745_32_1, 38113_250_8) were deleted, because their decision date is NA.
  Their `eu_commission_decision_date` is now stored as `NA` (#381).

### Other
- `pg_restore.sh`: the cleanup trap runs `hash -r`, so it still removes the
  multi-GB archive copy from the container after the `docker` binary moved
  during a long restore
- `test_e2e_summary_synonym_fallback` now checks only the refusal phrase
  (#384)

---

## Upgrade notes

1. **Apply `migrate_freeze_lei2company_canonical_matches.sql`**, then
   `schema_comments.sql`. The table does not refresh with new canonical
   names. Its defining `SELECT` is in the migration.
2. **No new settings beyond** `CARTEL_LEGAL_PERIOD_MATCH_MONTHS` (default 12).
   `PIPELINE_LOG_DIR` now defaults to `<PRJ_ROOT_DIR>/logs`.
3. **Re-extract `legal_assessment_period`** with the new question (try it
   first with `--refresh-fact legal_assessment_period --limit 5 --only facts`).
   Then run `--filter-fact cartel_period_matches_legal_assessment`.

## Known limitations

- `legal_assessment_period` often starts too late: the LLM prefers a later
  formal step over an earlier informal one, in all three cases checked
  (open issue 20261127). `heideltime_event_agg` keeps at most 12 events, so
  an early step may never reach the prompt.
- `cartel_period` has the wrong end in two of those three cases (open issue
  20261127)
- #383 is still open: a single failed extraction ends a whole facts step
  with exit 1
- #381: decisions with no date in their text still have no
  `eu_commission_decision_date`, and therefore no `legal_assessment_period`
- The `case_summary` QA path returns an empty `evidence`, so
  `is_insufficient_answer` flags every summary answer (open issue 20261126)

---

# v0.2.2 — End-to-end pipeline orchestrator, decision dates and provenance

**Period:** 2026-11-07 (v0.2.0) to 2026-11-22
**Scope:** 41 commits, 161 files changed (+33k / -1k lines)

v0.2.0 added the steps that bring decisions into the corpus. Each step still
had to be started by hand, in the right order. This release adds one entry
point, `batch.Main_Main_Pipeline`, that plans and runs the whole chain from
loader file to report. It stops on a failure and resumes from the last
finished batch. The release also repairs `eu_commission_decision_date`, which
was wrong for a large share of decisions. It reconciles the facts against
the hand-maintained case index and makes NACE classification much more
accurate. Case summaries and reports now carry verification status and
source links.

---

## Highlights

- **`Main_Main_Pipeline` orchestrator**: prerequisite checks, a staleness
  planner, batched subprocess steps with live progress, and a resumable run state
- **`eu_commission_decision_date` repair** (#369, #379): the date comes from the
  decision's own "Done at Brussels" line. It now matches the date in the
  `DEC-AT` id for 36 of 39 decisions (was 15) and the human index year for
  517 of 529 (was 438).
- **NACE shortlist-then-pick**: the reranker builds a shortlist and the LLM
  picks from it. Against human labels, class accuracy rose from 26% to 63%.
- **Human index reconciliation** (`batch.Main_recon_human_index`): seeds the gold set and
  lists conflicts for review
- **Provenance in summaries and reports** (#355, code done): every summary
  chapter names its source facts and their verification status
- **BGE reranker on the RTX 5070** in fp16: 3.5x the throughput at half the VRAM

---

## New features

### Pipeline orchestration

| Component | What it does | Design doc |
|---|---|---|
| `Main_Main_Pipeline` | One CLI from download to report. It runs the prerequisites, offers an open plan or builds a new one, asks the operator when the estimate exceeds `PIPELINE_ASK_THRESHOLD_MIN`, and on the first failure stops and prints the resume command | [Design Main_Main_Pipeline](docs/Design%20Main_Main_Pipeline.md) |
| Prerequisites | Checks the DB, the document folder, the DGX (a health gate plus one real completion), other running batches, free local GPU memory and the fact catalogue. Every check must pass | |
| Staleness planner | Turns loader changes, new documents, changed fact inputs, completeness gaps and an opt-in chunk-age trigger into an ordered run plan with estimates | |
| Batch runner | Runs steps as subprocesses in batches of `PIPELINE_BATCH_SIZE` cases and writes the restart state after each batch. Plans are JSON files written atomically, and a PID-checked lock keeps a second orchestrator out | |

- A live progress bar for each step, with rate and ETA, follows the step's
  subprocess log. The plan is shown as a width-aware table.
- `--resume --skip-case ID` drops a decision that cannot succeed (for example,
  one with a dead download URL) from the open plan
- When every failure in a batch was an LLM timeout and at least one case
  succeeded, the batch exits with code 3. The run continues and the failed
  decisions are re-planned. A batch where every case times out still stops
  the run once it has at least `LLM_HUNG_SERVER_MIN_BATCH` cases.
- Decisions whose download URL changed are re-prepared, and all their facts
  except `case_summary` are re-extracted

### Facts

- **`--force-facts`** (`Main_ingest_generic_facts`) forces only the named facts.
  Their predecessors are read from the store, not re-extracted.
- **`--select-facts`** runs a fact closure without forcing it. The planner
  names the facts of every plain step, so new decisions and gaps get facts
  even when the YAML has `run_state_active: false`.
- **`facts.created_at` moves only when the value changes**, so staleness checks
  mean "changed after", not "rewritten after". Every attempt is still recorded
  in `fact_ingestion_audit_trail`.
- **`fact_dependency_manager`**: catalogue checks, a dependency graph and the
  execution order. The orchestrator refuses to start on a broken
  `FACT_EXTRACTOR.yaml`.
- **Title fallback** (`na_fallback_fact` YAML key): when an extraction returns
  NA, `TitleFallbackModule` infers the value from `case_title` and records a
  `derived_from` lineage edge. It is enabled for `products`, which now covers
  goods and services. The `services` fact is retired.
- **NACE shortlist-then-pick** (`NaceModule(level=group|class)`): BGE ranks all
  NACE 2.1 classes and the LLM picks one of the top `NACE_SHORTLIST_TOP_K` (25).
  On 139 labelled decisions: division 61% to 76%, group 45% to 63%, class 26%
  to 63%.
- **`DecisionDateModule`** (pipeline `decision_date`,
  `pipelines/legal/decision_date.py`): reads the date line, then the title
  date. It falls back to the LLM over `heideltime_event_agg` only when the
  text states no date. A value that disagrees with the `DEC-*` id date or the
  human index is downgraded to `weak_support` / `reference_conflict`.
- **`tools.decision_date_report`**: read-only baseline and dry-run comparison
  against the reference dates

### Gold set and QA

- **`batch.Main_recon_human_index`**: deterministic reconciliation of four
  columns of the hand-maintained case index against the extracted facts, with
  no LLM. Results go to the new table `celex_facts.human_index_recon`, and a
  `verdict` column records the human review
  ([human_index2facts_recon](docs/human_index2facts_recon.md))
- **Case summary layout** (`agent_dspy/case_summary_layout.py`, #355): the 10
  copy-only chapters are rendered from the stored values instead of LLM text,
  so the LLM writes 16 chapters instead of 25. Each chapter ends with its
  sources and their weakest verification status. A `References` chapter lists
  the best supporting chunk for each source fact. The summary is recorded as
  `derived_from` lineage, and the timestamp is no longer part of its value.
- **XLSX report**: a new `Facts (status)` sheet with verification status,
  score, update time and chunk links. The QA tool `case_facts` prints
  `name [status]: value`.
- Fabel 5.2 architecture and DB reviews:
  [ARCHITECTURE_REVIEW-Fabel5.2](docs/qa/ARCHITECTURE_REVIEW-Fabel5.2.md),
  [Fabel5.2-Review](docs/qa/Fabel5.2-Review.md)

### Ranker and LLM

- The GPU extra and both GPU lock files move to `torch==2.13.0+cu130`
  (sm_75 to sm_120). The `+cu126` build has no RTX 5070 kernels, so the
  reranker had been falling back to CPU without any error.
- `RERANKER_DTYPE` (default `auto`: float16 on CUDA, float32 on CPU). In an A/B
  over 100 decisions, fp16 returned the same chunk set in 6146 of 6146
  retrievals and the same NACE class in 716 of 716 decisions.
- `RERANKER_BATCH_SIZE` 32 to 16: the card is compute-bound, so a larger batch
  only uses more VRAM
- Local LLM evaluation ([Local LLM Eval](docs/Local%20LLM%20Eval.md)): `qwen3-coder:30b` stays the batch
  model. The 27% repeat churn came from Ollama's KV prefix cache, not from
  the model.

---

## Fixes

### Pipeline planner
- Loader rows are linked to the download audit by candidate URL, not by mapped
  id. In the old matching, all 187 rows shown as "added" had in fact been
  downloaded.
- A failed re-extraction no longer counts as checked. Stale facts behind a
  missing or NA predecessor are left out of the plan.
- Naive local timestamps are converted through the machine's IANA time zone
  before they are compared with `timestamptz` columns
- The "downloaded since" baseline is the finish of the last full run

### Decision date (#369, #379)
- Re-extracted 168 decisions, then re-ran the dependent facts, graph and
  summaries. The full re-verify over 782 decisions gave 759
  `verified_supported`, 19 `weak_support` / `reference_conflict`
  and 3 `unverified`.
- The three decisions that still disagree with the date in their `DEC-AT` id
  are registry errors: their text has the right date

### Other
- The industry chapter of `case_summary` no longer refers to the retired
  `services` fact
- Windows clones: removed `src/pipelines/nace/NACE_Tree.py`, which on a
  case-insensitive file system collided with `nace_tree.py`
- Test-suite fixes and a guard for the unittest suite runner

---

## Infrastructure

- The Postgres container name and bind mount are aligned in
  `scripts/pg_*.sh` and
  [INSTALL celex-facts](docs/infra/INSTALL%20celex-facts.md).
  `restore_pgsql.sh` is renamed to `pg_restore.sh`, and there is a new
  `pg_restore_app_role.sh`.
- `.claude/settings.json` and the `gpu-burn` clone are no longer tracked
- Spec-kit templates are added under `.specify/`

---

## Upgrade notes

1. **Reinstall the GPU extra** from the `cu130` index (driver 580 / CUDA 13.0
   or newer). Do not move to `cu132` without a driver that supports
   CUDA 13.2.
2. **Apply `migrate_human_index_recon.sql`**, then `schema_comments.sql`.
3. **New settings** (see `src/config/settings.py`): `PIPELINE_*` (loader file,
   ask threshold, batch size, state and log folders, minimum free GPU memory),
   `LLM_HUNG_SERVER_MIN_BATCH`, `RERANKER_DTYPE`, `NACE_SHORTLIST_TOP_K`,
   `HUMAN_INDEX_XLSX_PATH`, `SIZE_BAND_*_FROM_TOKENS`.
4. **Re-extract `products` and both NACE facts** to get the title fallback and
   the shortlist pick. The stored output format of the NACE facts is unchanged.
5. **Regenerate summaries (#355 run book)**:
   `.venv/bin/python -m batch.Main_ingest_generic_facts --filter-fact case_summary --overwrite`,
   then `batch.Main_verify_facts_backfill --fact-name case_summary`, then
   `reporting.report_celex_facts`.

## Known limitations

- #355 is not closed: the summary regeneration run book above still has to
  be run
- #381: 17 decisions state no adoption date in their text, and the LLM fallback
  has not been run for them yet
- Other open follow-ups are tracked in `ISSUES.md`

---

# v0.2.0 — Document acquisition pipeline, translation and deterministic facts

**Period:** 2026-10-18 (v0.1.0) to 2026-11-07
**Scope:** 165 commits, 294 files changed (+63k / -2k lines)

v0.1.0 assumed the decision corpus was already on disk as Markdown. This release
adds the steps before that: getting the decisions in. An ad-hoc list of EU
competition decisions can now go from a loader file to English, chunked,
fact-extracted Markdown, and every step leaves an audit trail in Postgres. The
release also adds two deterministic facts and hardens the HeidelTime cartel-period
pipeline, which now replaces the legacy LLM `cartel_period` fact.

---

## Highlights

- **HTTP document downloader** (`batch.Main_download_documents`) with a Postgres
  document registry, an atomic master descriptor JSON and an append-only audit
- **Registry back-fill and document lineage**: chunks and facts record the
  source document they came from
- **Master identity matching and registry de-duplication**
- **MinerU PDF to Markdown conversion** (`batch.Main_convert_pdf_markdown`)
  through the asynchronous MinerU Tasks API
- **Markdown translator** (`batch.Main_translate_markdown`): DSPy chunk
  translation into an English master document
- **Source document decision** (`batch.Main_decide_source_document`): a rule
  ladder that picks the valid Commission decision among undecided candidates
- **New deterministic facts**: `recitals_max` and `number_undertaking`
- **HeidelTime `cartel_period`** takes over from the legacy LLM fact
- **Fact completeness checker** (`tools.fact_completeness_checker`)

---

## New features

### Document acquisition

| Batch | What it does | Design doc |
|---|---|---|
| `Main_download_documents` | Reads a loader file (csv, xlsx or a plain URL list), picks one PDF per decision with an English-first candidate selector, downloads it and registers every candidate | [Design Downloader](docs/Design%20Downloader.md) |
| `Main_convert_pdf_markdown` | Converts registered PDFs to Markdown on a MinerU server, detects the language from the Markdown and keeps the registry and master JSON in sync | [Design Mineru PDF 2 MD](docs/Design%20Mineru%20PDF%202%20MD.md) |
| `Main_decide_source_document` | Resolves `undecided` decisions from MinerU Markdown evidence: title-page "COMMISSION DECISION of", rejects summaries, letters and superseded combined decisions, merges documents the corpus already holds | [Design Source Decision](docs/Design%20Source%20Decision.md) |
| `Main_translate_markdown` | Translates a non-English source Markdown into `<stem>_EN.md`, atomically per decision, and makes it the master document; the original stays referenced | [Design Translator](docs/Design%20Translator.md) |

**Downloader details**

- Validated HTTPS PDF fetcher: never raises, rejects insecure redirects, retries
  with `tenacity`, and allows plain HTTP only when the payload is a valid PDF
- EUR-Lex PDFs are fetched from the Cellar REST API; EUR-Lex bot checks are
  recorded as an `access_challenge` failure
- Identifier rules enforce real CELEX syntax and handle collisions in every
  decision-id branch, with provisional ids for non-PDF candidates
- A failures view lists every failed candidate, so "what is still missing" is one
  query
- New schema: `document_registry`, `decision_registry`, `celex_number`, `is_source`,
  lineage foreign keys and conversion, translation and download audit tables

**Lineage and identity**

- Chunks and facts carry a `document_id`. A back-fill
  (`--limit N` for test runs) fills it in for existing rows.
- Master back-fill mapper with offline mode; existing master entries only fill
  blank standard keys
- Master identity matching by URL (date-guarded), case number tie-break and a
  content-hash safety net
- Registry de-duplication batch: re-points duplicates to the master key and
  deletes only on hard evidence; it can be re-run safely

**Conversion and translation**

- MinerU client with queue-aware deadlines, a submission limit, an upload-abort
  audit and atomic result placement (stem-named sidecars, shared images folder)
- The converter only consumes paths: Markdown paths are set at registration
  (`mineru/<pdf stem>.md`), never built by the converter
- DSPy translator with a per-chunk language check that rejects only
  source-language echoes; it uses a plain-text output field so bracketed Markdown
  is not truncated
- `TokenTargetMarkdownSplitter` gains optional sentence-aware separators for its
  fallback split
- RAG ingest gains a **lazy mode** that skips decisions that already have chunks

### Facts

- **`recitals_max`**: a deterministic recital counter that scores the longest
  recital chain and counts only recitals before the operative part. A corpus
  validation report is included in `docs/`.
- **`number_undertaking`**: a deterministic count of distinct legal units from
  `companies_investigated`, de-duplicated on the company stem
- **HeidelTime `cartel_period`** is gated on `case_commission_infringement` and
  replaces the retired LLM `cartel_period` fact under the same name
- **`tools.fact_completeness_checker`** separates real fact gaps from expected
  absences and from facts that are stored but empty
  ([design doc](docs/Design%20fact%20completeness%20checker.md))
- **`tools.heideltime_acceptance_report`** compares facts before and after a
  re-run

---

## Fixes

### HeidelTime
- One shared partial-date parser validates every event date
- Cartel periods with partial precision (year or month only) are kept downstream
- Bounded `event_agg` and `cartel_period` prompts; conduct selection gets its own
  output schema and is capped to the earliest and latest event per batch
- A null cartel-period envelope is treated as "no period" instead of an error

### Database
- `facts_cartel_legal_period_vw` compared the cartel period with itself; it now
  projects the legal period correctly
- `question2fact2embeddings.fk_fact_id` gets an `ON DELETE CASCADE` foreign key
  to `facts`; 316 orphan rows were removed after a backup
- Registry migrations use lock timeouts, `NOT VALID` foreign keys and views that
  can be re-created

### Source decision and translation
- Corpus identity is matched by case and date, using the document's own title
  date; a same-language match also needs the same subject
- A downloader re-run keeps a decided source selection
- An undeterminable language is audited as `skipped`, not `failed`

---

## Security and dependencies

- Dependency bumps for known vulnerabilities: `requests>=2.33`, `mistune>=3.3`,
  `weasyprint>=70`, applied to `pyproject.toml` and all lock files
  (`requirements*.txt`)
- New direct dependencies: `tenacity` (fetcher retries) and `openpyxl` (xlsx loaders)
- The README now cites the Zenodo DOI
  [10.5281/zenodo.23481580](https://zenodo.org/uploads/23481580)

---

## Upgrade notes

1. **Apply the migrations** in `src/pipelines/rag/pgvector/` for the document
   registry, lineage, conversion and translation audits, and the decision merge,
   then apply `schema_comments.sql`.
2. **Run the lineage back-fill** so existing chunks and facts get a `document_id`.
3. **Re-run facts** that depend on `cartel_period`. The fact is now produced by the
   `heideltime_cartel_period` pipeline; `FACT_EXTRACTOR.yaml` has been updated.
4. **New settings**: MinerU server and deadlines, and download review limits
   (for example `DOWNLOAD_REVIEW_MAX_CASE_PDFS`). See `src/config/settings.py`.
5. The ingestion run book (step order: back-fill, download, convert, decide,
   translate, ingest) is in section 10 of
   [Design Downloader](docs/Design%20Downloader.md). Run all commands from the
   repository root, for example `.venv/bin/python -m batch.Main_download_documents`.

## Known limitations

Open follow-ups are tracked in `ISSUES.md`. They include the downloader and
registry back-fill residuals from the final reviews, re-chunking of decisions whose
Markdown changed since the April splitter change, and translation back-fill
follow-ups.
