#!/usr/bin/env bash
# Nightly runner for the Panopto + Verbit pipeline (Linux / macOS / cron).
# Same five steps as run_pipeline.ps1; all append to ONE log per run.
#
#   0 2 * * *  /opt/panopto-verbit-canvas/run_pipeline.sh
#
# Steps 3-5 exit 0 with "disabled" when audio description or the Zoom group
# sync is not configured in .env, so nothing here needs editing per campus.
set -u
cd "$(dirname "$(readlink -f "$0")")"
PY="./.venv/bin/python"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright"
TS="$(date +%Y%m%d_%H%M%S)"
LOG="output/logs/nightly_${TS}.log"
mkdir -p "$(dirname "$LOG")"
export PIPELINE_LOG_FILE="$LOG"

step() {
  printf '\n%s\n=== STEP %s/5: %s  (%s)\n%s\n' \
    "$(printf '=%.0s' {1..78})" "$1" "$2" "$(date +%H:%M:%S)" "$(printf '=%.0s' {1..78})" >> "$LOG"
}

echo "### nightly run started $(date '+%Y-%m-%d %H:%M:%S') ###" >> "$LOG"

step 1 "main.py --apply  (Canvas tab + caption provider)"
"$PY" main.py --apply; CAPTION_EXIT=$?

step 2 "provisioner.py  (create missing Panopto folders)"
"$PY" provisioner.py --workers 6

step 3 "folder_defaults.py --apply  (AD default + meeting import)"
"$PY" folder_defaults.py --apply

step 4 "ad_sweep.py --apply  (AD safety net)"
"$PY" ad_sweep.py --apply; AD_EXIT=$?

step 5 "zoom_group_sync.py --apply  (Zoom faculty group sync)"
"$PY" zoom_group_sync.py --apply

echo "### nightly run finished $(date '+%Y-%m-%d %H:%M:%S') ###" >> "$LOG"

# Fail the job if the caption pipeline failed; otherwise report AD.
[ "$CAPTION_EXIT" -ne 0 ] && exit "$CAPTION_EXIT"
exit "$AD_EXIT"
