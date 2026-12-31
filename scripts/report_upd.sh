#!/usr/bin/env bash
# Refresh the three fact reports and copy them into the repo's reports/ folder.
#
# 1. reporting.report_celex_facts      -> celex_fact_report_<ts>.xlsx      (settings.REPORT_PATH)
# 2. reporting.report_eddy_celex_facts -> eddy_celex_fact_report_<ts>.xlsx (settings.REPORT_PATH),
#    fed the workbook from step 1 via --facts-report so both describe the same snapshot.
# 3. reporting.report_niki_celex_facts -> niki_celex_fact_report_<ts>.xlsx (settings.REPORT_PATH),
#    built on the workbooks from steps 1 and 2 (no database), joined with settings.REPORT_NIKI_HUMAN_XLSX_PATH.
#
# The standard report logs and swallows its own exceptions (exit 0), so success is
# judged by a new workbook appearing, not by the exit code.
#
# Usage: scripts/report_upd.sh
set -euo pipefail

PRJ_ROOT="~/a/celex-facts"
cd "$PRJ_ROOT"
export PYTHONPATH="$PRJ_ROOT/src"
PY="$PRJ_ROOT/.venv/bin/python"
DEST="$PRJ_ROOT/reports"

# Importing settings logs to stdout, so tag the value and pick out that line.
REPORT_DIR="$("$PY" -c 'from config.settings import settings; print("REPORT_PATH=" + settings.REPORT_PATH)' 2>/dev/null \
    | sed -n 's/^REPORT_PATH=//p')"
if [ -z "$REPORT_DIR" ]; then
    echo "[report_upd] ERROR: could not resolve settings.REPORT_PATH" >&2
    exit 1
fi
mkdir -p "$REPORT_DIR"

# Marker file: only workbooks written after this point count as produced by this run.
MARKER="$(mktemp)"
trap 'rm -f "$MARKER"' EXIT

newest_since_marker() {
    # $1 = filename glob; prints the newest matching file newer than $MARKER, if any.
    find "$REPORT_DIR" -maxdepth 1 -type f -name "$1" -newer "$MARKER" -printf '%T@ %p\n' \
        | sort -nr | head -n 1 | cut -d' ' -f2-
}

echo "[report_upd] standard report -> $REPORT_DIR"
"$PY" -m reporting.report_celex_facts
FACTS_REPORT="$(newest_since_marker 'celex_fact_report_*.xlsx')"
if [ -z "$FACTS_REPORT" ]; then
    echo "[report_upd] ERROR: standard report produced no workbook; see log above" >&2
    exit 1
fi
echo "[report_upd] standard report: $FACTS_REPORT"

echo "[report_upd] eddy report"
"$PY" -m reporting.report_eddy_celex_facts --facts-report "$FACTS_REPORT" --output-dir "$REPORT_DIR"
EDDY_REPORT="$(newest_since_marker 'eddy_celex_fact_report_*.xlsx')"
if [ -z "$EDDY_REPORT" ]; then
    echo "[report_upd] ERROR: eddy report produced no workbook; see log above" >&2
    exit 1
fi
echo "[report_upd] eddy report: $EDDY_REPORT"

echo "[report_upd] niki report"
"$PY" -m reporting.report_niki_celex_facts --eddy-report "$EDDY_REPORT" --facts-report "$FACTS_REPORT" --output-dir "$REPORT_DIR"
NIKI_REPORT="$(newest_since_marker 'niki_celex_fact_report_*.xlsx')"
if [ -z "$NIKI_REPORT" ]; then
    echo "[report_upd] ERROR: niki report produced no workbook; see log above" >&2
    exit 1
fi
echo "[report_upd] niki report: $NIKI_REPORT"

mkdir -p "$DEST"
if [ "$(realpath "$REPORT_DIR")" != "$(realpath "$DEST")" ]; then
    cp -p "$FACTS_REPORT" "$EDDY_REPORT" "$NIKI_REPORT" "$DEST/"
fi
echo "[report_upd] copied to $DEST:"
echo "  $(basename "$FACTS_REPORT")"
echo "  $(basename "$EDDY_REPORT")"
echo "  $(basename "$NIKI_REPORT")"
