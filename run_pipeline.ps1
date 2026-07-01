# Scheduled runner for the Panopto + Verbit pipeline.
# Runs a full --apply and writes a timestamped log to .\output\logs\.
# Uses the venv's python directly (no activation needed for scheduled tasks).

Set-Location -Path $PSScriptRoot
$ts = Get-Date -Format "yyyyMMdd_HHmmss"
New-Item -ItemType Directory -Force -Path ".\output\logs" | Out-Null
$log = ".\output\logs\run_$ts.log"

"[{0}] starting apply run" -f (Get-Date) | Tee-Object -FilePath $log

& ".\.venv\Scripts\python.exe" main.py --apply *>&1 | Tee-Object -FilePath $log -Append

"[{0}] finished (exit $LASTEXITCODE)" -f (Get-Date) | Tee-Object -FilePath $log -Append
