# panopto-verbit-canvas

Nightly automation that keeps every current-term Canvas course wired up for
accessibility in Panopto. Built at CSU East Bay; written so any campus running
**Canvas + Panopto + Verbit** can deploy it with a filled-in `.env` and no code
changes.

* **Panopto course folders** exist for every course that has an instructor
* **Captions**: course and "My Recordings" folders default to your Verbit
  caption provider (e.g. Verbit Captivate)
* **Audio description** (optional): folders default to your AD provider
  (e.g. AI-Extended AD), with a per-video safety-net sweep
* **Canvas**: the Panopto course-nav tab is enabled where it was hidden
* **Course copies**: empty folders of copied courses get the source course's
  videos (safety net for Panopto's native Course Copy)
* **Zoom** (optional): the Panopto group the Zoom integration imports for is
  kept in step with current-term faculty

Runs unattended from Task Scheduler (`run_pipeline.ps1`) or cron
(`run_pipeline.sh`). Every write-capable script is **dry-run by default** and
requires `--apply`.

---

## Quick start (new campus)

```bash
git clone https://github.com/oshrizak/panopto-verbit-canvas.git
cd panopto-verbit-canvas
python -m venv .venv && . .venv/bin/activate     # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m playwright install chromium            # provisioner + folder_defaults
cp .env.example .env                             # fill in credentials (SETUP.md walks through it)
python discover.py                               # prints the tenant-specific ids for .env
python audit.py providers                        # caption provider GUIDs -> VERBIT_PROVIDER_ID etc.
python ad_sweep.py --list-providers              # AD provider instance id (optional)
python preflight.py                              # DB-or-Canvas / Canvas / Panopto must all PASS
python main.py --dry-run --limit 25              # see what WOULD change
python main.py --apply                           # go
```

`SETUP.md` is the step-by-step version; `DEPLOY-windows-server.md` covers the
unattended server install.

### Where the course list comes from

| `COURSE_SOURCE` | Needs | Notes |
|---|---|---|
| `canvas` (default) | a Canvas admin token | Terms, courses and teachers from the Canvas REST API. Login ids are resolved once per teacher and cached in `output/state/canvas_users.json`. Nothing else to set up. |
| `db` | read access to a MariaDB/MySQL provisioning DB with `prov_courses`, `prov_terms`, `prov_enrollments`, `prov_users`, `prov_sections` | Faster on very large tenants. CSU East Bay runs this way. |

Both return the same course objects; every script reads them through
`course_source.py`, so the choice is a one-line `.env` change.

"Current term" is self-advancing: every term whose end date is today or
later. With the Canvas source, terms that have **no** end date (Canvas's
"Default Term" and other open-ended sandbox terms) are skipped unless you list
them in `CANVAS_TERM_IDS`.

---

## Nightly pipeline

`run_pipeline.ps1` / `run_pipeline.sh` run these in order. All steps append to
a **single** log per run, `output/logs/nightly_<timestamp>.log`, with a banner
between steps. (The runner sets `PIPELINE_LOG_FILE`; run a script by hand
without that variable and it falls back to its own timestamped file.)

| # | Step | What it does | Needs |
|---|------|--------------|-------|
| 1 | `main.py --apply` | Canvas Panopto nav tab; sets the caption provider on course + personal folders; course-copy reconciliation | always runs |
| 2 | `provisioner.py` | Creates Panopto folders for unprovisioned courses via a Canvas LTI launch; sets captions on new folders | `PANOPTO_LTI_TOOL_ID`, Playwright |
| 3 | `folder_defaults.py --apply` | Folder defaults: AD provider; Meeting Import = only if the meeting host enabled it | `VERBIT_AD_PROVIDER_INSTANCE_ID`, Playwright |
| 4 | `ad_sweep.py --apply` | Requests AD on any eligible video the folder default missed | `VERBIT_AD_PROVIDER_INSTANCE_ID` |
| 5 | `zoom_group_sync.py --apply` | Current-term teachers of record → the Panopto group the Zoom integration imports for | `ZOOM_FACULTY_SYNC=true` |

Steps 3–5 are optional. When their `.env` values are blank or disabled the
script logs "disabled" and exits 0, so the runner needs no edits per campus.

### Why provisioning takes two steps

Panopto only creates a course folder from a real LTI launch, so `provisioner.py`
launches the tool through Canvas **acting as an instructor**. Canvas refuses
`as_user_id` when the target's permissions are not a subset of the caller's, so
instructors who are themselves admins/designers return **403**.

`provisioner.py` handles both cases automatically:

1. It tries **every** teacher on a course in turn; a 403 on one instructor no
   longer condemns the course.
2. If *all* instructors refuse, it falls back to launching as the **token
   owner** (a root admin), which needs no masquerade at all. Disable with
   `--no-self-fallback`.

### Why audio description takes two steps

Panopto's REST API exposes the folder **caption** provider but **not** the
audio-description default (only `/accessibility/bulk/{preview,schedule}` and
the caption field exist). So:

* `folder_defaults.py` drives the folder Settings page the way the UI does (an
  ASP.NET `__doPostBack` on `ADProviderDropDown`), authenticated by bridging the
  OAuth token to a web session via `/api/v1/auth/legacyLogin`. This is an
  **unsupported internal endpoint** and can break if Panopto changes the UI.
* `ad_sweep.py` is the safety net: it uses the **supported** bulk accessibility
  API to request AD per video on anything eligible. If step 3 ever breaks, AD
  coverage continues here (up to a day's lag instead of instant).

Both are idempotent. `ad_sweep.py` also keeps an attempt ledger
(`output/state/ad_sweep_attempts.json`) so a video the provider keeps rejecting
(audio-only Zoom imports, for example) is not re-ordered every night: at most
`AD_SWEEP_MAX_ATTEMPTS` orders, never sooner than `AD_SWEEP_RETRY_DAYS` apart,
and never for sessions shorter than `AD_SWEEP_MIN_SECONDS`.

### Caption policy

A folder's caption provider is changed **only** if it has no provider yet or is
on one of `REPLACEABLE_PROVIDER_IDS` (typically Panopto's "Automatic Machine
Captions" and any retired Verbit tier). Folders on human-caption, AST or
accommodation providers are left untouched. `python audit.py providers` shows
how each provider on your site will be treated (TARGET / replaceable /
PROTECTED).

---

## Operational tools (run manually)

| Command | Purpose |
|---------|---------|
| `discover.py` | Prints the tenant-specific `.env` values (providers, LTI tool id, Users folder, Canvas terms) |
| `audit.py coverage` | Funnel: courses → teachers → folders → gaps. Writes `output/coverage.csv` |
| `audit.py coverage --captions` | ...also reads each folder's caption provider (slower) |
| `audit.py skipped` | Courses that have a teacher but still no Panopto folder |
| `audit.py providers` | Caption provider GUIDs/names + how the pipeline treats each |
| `ad_sweep.py --list-providers` | Audio-description providers + `ProviderInstanceId` for `.env` |
| `ad_sweep.py --course <id>` | Preview/request AD for one course on demand (`--apply`) |
| `ad_sweep.py --sessions <guid,guid>` | AD for specific videos |
| `main.py --history --apply` | One-time course-copy backfill over past-term courses |
| `preflight.py` | Connectivity check (course source, Canvas, Panopto) |

### Canvas token requirements

The `CANVAS_API_TOKEN` owner needs **root account admin**. `provisioner.py`
additionally needs **"Users - act as"**; without it provisioning falls back to
launching as the token owner for every course.

---

## Caching

Slow checks are cached under `output/state/` so repeat runs stay fast. Only
`--apply` runs write the pipeline caches, so dry runs remain side-effect free.

| Cache | Skips |
|-------|-------|
| `enabled_tabs.json` | Canvas nav-tab check for courses already enabled |
| `coursecopy_done.json` | Course-copy reconciliation for settled courses |
| `ad_default_done.json` | Settings page load for folders whose AD + meeting-import defaults are confirmed |
| `ad_sweep_attempts.json` | AD orders already placed (the attempt ledger) |
| `zoom_faculty_sync.json` | login → Panopto user GUID lookups for the Zoom group |
| `canvas_users.json` | login id / email per teacher (Canvas course source) |

The AD cache matters most: Panopto exposes no API to *read* a folder's AD
default, so verifying one costs a browser page load. Keys include the provider
instance id, so changing `VERBIT_AD_PROVIDER_INSTANCE_ID` invalidates it
automatically. Force a full re-check with `folder_defaults.py --apply --no-cache`.

### Meeting Import

`folder_defaults.py` sets Meeting Import to **"Import meetings only if the
meeting host has import enabled"** (Panopto's own default). The permissive
option pulls *every* recorded meeting into the course folder regardless of host
intent, which sweeps in office hours, advising and exam reviews: a privacy
problem that outweighs the captioning benefit. Faculty who want a Zoom recording
captioned enable import on that meeting; it then inherits the folder's caption
and AD defaults automatically. Set `FOLDER_DEFAULTS_MEETING_IMPORT=false` (or
`--no-meeting-import`) to leave the setting alone.

---

## Sharing with other campuses

Everything campus-specific lives in `.env` (gitignored). The repo ships no
provider GUIDs, folder ids, account names or hostnames, so a fork or clone is
safe to publish and `git pull` never touches your configuration. See
`CHANGELOG.md` for what changed between releases.

## License

MIT. See `LICENSE`.
