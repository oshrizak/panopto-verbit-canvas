# Changelog

## 2.0.0 (2026-11)

Portable release: everything campus-specific now lives in `.env`, and the
course list can come straight from the Canvas API, so any Canvas + Panopto +
Verbit campus can deploy without a provisioning database or code edits.

### Added
- `course_source.py`: single entry point every script uses for courses and
  teachers. `COURSE_SOURCE=canvas` (new, default) or `db` (the original
  MariaDB `prov_*` query).
- `canvas_source.py`: Canvas REST course source. Selects terms whose end date
  is today or later (or `CANVAS_TERM_IDS`), lists courses with their teachers
  per account (`CANVAS_ACCOUNT_ID`), resolves login ids / emails once per
  teacher and caches them in `output/state/canvas_users.json`.
- `ad_sweep.py --list-providers`: prints the audio-description providers and
  the `ProviderInstanceId` the `.env` needs (previously found by hand).
- `audit.py providers` labels every provider on the site TARGET /
  replaceable / PROTECTED from your `.env` instead of a hardcoded table.
- `discover.py` restored (it had been dropped from the server copy) and now
  also prints the Canvas account and terms the Canvas source would select.
- `run_pipeline.sh` for Linux/macOS cron, mirroring `run_pipeline.ps1`.
- Feature flags: `AD_ENABLED` (implied off when
  `VERBIT_AD_PROVIDER_INSTANCE_ID` is blank), `FOLDER_DEFAULTS_MEETING_IMPORT`,
  `ZOOM_FACULTY_SYNC`. Optional steps log "disabled" and exit 0 so the nightly
  runner is identical on every campus.
- `.env.example` now documents every key the code reads (the AD guard rails
  and Zoom group keys were missing before).

### Changed
- No tenant defaults in `config.py`: `VERBIT_PROVIDER_ID`,
  `REPLACEABLE_PROVIDER_IDS`, `VERBIT_AD_PROVIDER_ID`,
  `VERBIT_AD_PROVIDER_INSTANCE_ID` and `PANOPTO_PERSONAL_FOLDER_PREFIX` must be
  set in `.env`. **Existing deployments: copy these from the old defaults into
  `.env` before updating** (`python audit.py providers` and
  `python ad_sweep.py --list-providers` print them).
- `provisioner.py`, `ad_sweep.py`, `folder_defaults.py`, `zoom_group_sync.py`,
  `audit.py` and `preflight.py` no longer carry their own SQL; they read
  through `course_source.py`.
- DB source: the main pipeline now matches teacher roles with
  `LIKE '%teacher%'` (as the other scripts already did) instead of
  `= 'teacher'`, and returns Canvas user ids alongside names/logins/emails,
  with the four lists kept aligned per course.
- `canvas_client.py`: retry on Canvas 429 / 403 rate limiting and 5xx; new
  `get_paged()` follows `Link: rel="next"`.
- README, SETUP and DEPLOY rewritten for a multi-campus audience.

### Removed
- `verify.py` (superseded by `audit.py coverage`).
- The CSU East Bay provider GUID table in `audit.py`.

## 1.x (2026-08 to 2026-09, CSU East Bay production)

- Nightly runner with five steps and one log per run.
- `audit.py` consolidating `verify.py`, `audit_providers.py`,
  `coverage_audit.py`, `list_providers.py`.
- `provisioner.py`: try every instructor, then fall back to the token owner.
- `folder_defaults.py`: AD default + Meeting Import via the Settings page.
- `ad_sweep.py` with the attempt ledger (2026-09-14) so sessions the provider
  rejects are not re-ordered nightly.
- `zoom_group_sync.py` (2026-09-17): Zoom faculty group membership.
- Course-copy reconciliation (`coursecopy.py`) and `main.py --history`.
