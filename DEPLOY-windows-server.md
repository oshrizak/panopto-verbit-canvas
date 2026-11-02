# Deploying on Windows Server (unattended nightly run)

Goal: run the nightly pipeline (`run_pipeline.ps1`) unattended on a campus
server, using the `.env` you validated on a workstation. A server is better than a workstation here
— always on, always on the campus network, so no sleep/VPN gaps.

Run everything below **on the server** (RDP in as an admin).

---

## 1. Install prerequisites

- **Python 3.10+** — download from python.org, run the installer, check
  **"Add python.exe to PATH"** and install for all users. Verify:
  ```powershell
  py --version
  ```
- (Optional) **Git**, only if you'll pull updates from GitHub.

## 2. Put the code + config on the server

Pick a stable location outside a user profile, e.g. **`C:\PanoptoVerbit`**.

**Option A — copy the working folder (simplest, keeps your validated `.env`):**
Copy your working checkout — including its `.env` — onto the server via RDP
drive-redirect or a file share, into `C:\PanoptoVerbit`.
Do NOT email/upload `.env` anywhere; move it directly (it holds real secrets).
You can skip copying `.venv\` and `output\` — they get recreated.

**Option B — clone the public repo, then add `.env`:**
```powershell
cd C:\
git clone https://github.com/oshrizak/panopto-verbit-canvas.git PanoptoVerbit
```
Then create `C:\PanoptoVerbit\.env` and paste in your real values (the public
repo ships only `.env.example`). Use this if you want `git pull` updates.

## 3. Create the environment

```powershell
cd C:\PanoptoVerbit
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
py -m playwright install chromium      # provisioner.py + folder_defaults.py
```

`run_pipeline.ps1` sets `PLAYWRIGHT_BROWSERS_PATH` to `.playwright` inside the
install folder so the scheduled task finds Chromium regardless of which account
runs it; install the browser with that variable set:

```powershell
$env:PLAYWRIGHT_BROWSERS_PATH = "C:\PanoptoVerbit\.playwright"
py -m playwright install chromium
```

## 4. Verify connectivity FROM the server

```powershell
py preflight.py
```
All three (course source / Canvas / Panopto) must say PASS. With
`COURSE_SOURCE=db`, a failing source check usually means the server needs
network/firewall access to your DB host:port.

Then a real smoke test:
```powershell
py main.py --dry-run --limit 25
```

## 5. Lock down the .env

It contains plaintext credentials, so restrict it to admins + the service account:
```powershell
icacls C:\PanoptoVerbit\.env /inheritance:r /grant:r "Administrators:R" "DOMAIN\svc-account:R"
```

## 6. Register the nightly scheduled task (runs whether logged on or not)

Use a dedicated service account (recommended) or an admin account. The account
needs "Log on as a batch job" rights and access to `C:\PanoptoVerbit`.

```powershell
schtasks /Create /TN "Panopto Verbit Enablement" ^
  /TR "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"C:\PanoptoVerbit\run_pipeline.ps1\"" ^
  /SC DAILY /ST 02:00 /RU "DOMAIN\svc-account" /RP * /RL HIGHEST
```
- `/RU` = run-as account; `/RP *` prompts for its password securely.
- Runs unattended even when no one is logged in (no `-WakeToRun` needed — the
  server is always on).
- `run_pipeline.ps1` `Set-Location`s to its own folder and calls the venv's
  Python directly, so the task's start-in directory doesn't matter.

Test the task immediately (don't wait for 2 AM):
```powershell
schtasks /Run /TN "Panopto Verbit Enablement"
```
Then check `C:\PanoptoVerbit\output\logs\` for the run log.

## 7. Ongoing

- The scheduled task runs all five steps of `run_pipeline.ps1` every night; the
  log is `output\logs\nightly_<timestamp>.log`. The task reports failure only
  when the caption step (`main.py`) or the AD sweep fails.
- Steps that aren't configured for your campus (audio description, Zoom group
  sync) log "disabled" and exit 0; no runner edits are needed.
- **Audits**: `py audit.py coverage` anytime (`output\coverage.csv`).
- **Updates** (Option B): `cd C:\PanoptoVerbit; git pull` (your `.env` and
  `output\` are git-ignored, so they're untouched). Re-run `py preflight.py`
  after an update that adds new `.env` keys (see `CHANGELOG.md`).

## Notes

- Keep the machine's clock/timezone correct so 2 AM fires when you expect.
- If PowerShell blocks `run_pipeline.ps1`, the task's `-ExecutionPolicy Bypass`
  already handles it; for manual runs use `powershell -ExecutionPolicy Bypass`.
- Everything sensitive lives only in `C:\PanoptoVerbit\.env` on the server —
  never in the repo.
