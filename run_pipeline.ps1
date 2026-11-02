# Nightly runner for the Panopto + Verbit pipeline.
#
# All five steps append to ONE log: .\output\logs\nightly_<ts>.log
# (PIPELINE_LOG_FILE tells each script to reuse it instead of making its own).
#
#   1) main.py           Canvas Panopto nav tab + Verbit Captivate captions on
#                        course + personal folders; course-copy reconciliation
#   2) provisioner.py    create Panopto folders for unprovisioned courses --
#                        tries every instructor, then falls back to launching as
#                        the token owner; sets captions on new folders
#   3) folder_defaults.py folder defaults: AD = AI-Extended, and Meeting
#                        Import = only if the host enabled it
#   4) ad_sweep.py       safety net: request AD on any eligible video the folder
#                        default missed
#   5) zoom_group_sync.py current-term teachers of record -> "Zoom Faculty"
#                        user group (who the Zoom integration imports for)
#
# Steps 3-5 are optional: each one reads .env and exits 0 with "disabled" when
# audio description (VERBIT_AD_PROVIDER_INSTANCE_ID) or the Zoom group sync
# (ZOOM_FACULTY_SYNC) is not configured, so this runner needs no edits per campus.
#
# Register with Task Scheduler (see DEPLOY-windows-server.md); runs from the
# folder it lives in, so the install path does not matter.

Set-Location -Path $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"
$env:PLAYWRIGHT_BROWSERS_PATH = "$PSScriptRoot\.playwright"
$ts  = Get-Date -Format "yyyyMMdd_HHmmss"
$log = Join-Path $PSScriptRoot "output\logs\nightly_$ts.log"
New-Item -ItemType Directory -Force -Path (Split-Path $log) | Out-Null
$env:PIPELINE_LOG_FILE = $log

function Step($n, $name) {
    $line = "=" * 78
    Add-Content $log "`r`n$line`r`n=== STEP $n/5: $name  ($(Get-Date -Format 'HH:mm:ss')) `r`n$line"
}

Add-Content $log "### nightly run started $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ###"

Step 1 "main.py --apply  (Canvas tab + Captivate captions)"
& $py main.py --apply
$captionExit = $LASTEXITCODE

Step 2 "provisioner.py  (create missing Panopto folders)"
& $py provisioner.py --workers 6

Step 3 "folder_defaults.py --apply  (AD default + meeting import)"
& $py folder_defaults.py --apply

Step 4 "ad_sweep.py --apply  (AD safety net)"
& $py ad_sweep.py --apply
$adExit = $LASTEXITCODE

Step 5 "zoom_group_sync.py --apply  (Zoom Faculty group sync)"
& $py zoom_group_sync.py --apply

Add-Content $log "`r`n### nightly run finished $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ###"
Remove-Item Env:\PIPELINE_LOG_FILE -ErrorAction SilentlyContinue

# Fail the scheduled task if the caption pipeline failed; otherwise report AD.
if ($captionExit -ne 0) { exit $captionExit }
exit $adExit
