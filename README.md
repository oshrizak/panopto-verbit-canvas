# Panopto + Verbit caption enablement for Canvas

Automation that makes sure a caption provider (built for **Verbit**, works with
any Panopto caption provider) is enabled across your Panopto content tied to
**Canvas** — with an optional pass that pre-provisions the Panopto folders
themselves. Built by a CSU campus for the CSU accessibility (ATI / Title II)
effort and shared for other institutions on the same Canvas + Panopto stack.

It does three things, each a separate tool you can run independently:

1. **`pipeline.py`** (the daily job) — for every current-term Canvas course:
   enables the Panopto course-nav tool where it's hidden, finds the provisioned
   Panopto course folder, and sets your target caption provider (Verbit) on it —
   plus each instructor's personal "My Recordings" folder. Idempotent,
   rate-limited, resumable, logged.
2. **`provisioner.py`** (one-time backfill) — for courses that have no Panopto
   folder yet, runs the Canvas LTI launch *as the instructor* (headless browser)
   to create the folder, then sets Verbit. Optional; only needed if you want
   folders to exist before an instructor first uses Panopto.
3. **`verify.py`** (audit) — read-only report of which courses have a folder and
   whether it's on Verbit. Writes `output/verification.csv`.

## Why it's built the way it is (findings other schools will hit)

- **Provisioning is LMS-only.** Panopto restricts folder provisioning to the LMS
  integration, so a Panopto course folder can only be created by a real LTI
  launch. The provisioner reproduces that with Canvas "Act as User" + a headless
  browser (Playwright). LTI 1.3's OIDC/JWT launch only completes in a real
  browser, not a plain HTTP call.
- **Folders are linked by external *context*, not ExternalId.** LMS-provisioned
  folders store the Canvas link as `<provider>\<canvas_course_id>` (e.g.
  `canvasprod\12345`). Look them up with `GetAllFoldersWithExternalContextByExternalId`,
  which requires Panopto SOAP **API v4.6** (not 4.2). Pass the id array as an
  explicit `ArrayOfstring` or zeep sends only the first id.
- **Two Panopto auth modes.** REST uses an OAuth2 bearer (password grant). SOAP
  rejects bearer tokens — it authenticates with the legacy `AuthenticationInfo`
  (UserKey + Password); the WSDL must be fetched anonymously.
- **Personal folders aren't searchable.** Every user's "My Recordings" folder is
  named `<prefix><login_id>` (your SSO provider prefix) under a single "Users"
  parent — enumerate that parent and match by `login_id`.
- **Rate limit: 5 req/sec** on Panopto REST. The client self-throttles under it
  and retries 429s + transient drops. Large SOAP responses can trip Python's
  100-header cap, so the client raises `http.client._MAXHEADERS`.
- **Caption ordering for *existing* videos is admin-side.** There's no public API
  to order captions from a provider; folder settings only affect *new* content.
  `--count-sessions` produces a `backfill_worklist.csv` to hand to Panopto.

## Requirements

- Python 3.10+
- A Panopto **admin service account** with a local (non-SSO) password, and a
  Panopto OAuth2 API client ("User Based Server Application").
- A Canvas API token. For `provisioner.py`, the token needs the **"Users - act
  as"** permission.
- Read access to your Panopto→Canvas provisioning database (the `prov_*` tables).
  Adjust `db_source.py` if your schema differs.
- For `provisioner.py`: `pip install playwright && python -m playwright install chromium`

```bash
pip install -r requirements.txt
cp .env.example .env      # then fill in every value
python discover.py        # prints the tenant-specific ids to paste into .env
python preflight.py       # verifies DB + Canvas + Panopto connectivity
```

**New to this? Follow [SETUP.md](SETUP.md)** — a step-by-step guide (creating the
Panopto API client + service account, the Canvas token, DB access, and getting
every value) written for someone who hasn't used these APIs before.

### Finding your tenant's values

First set your *credentials* in `.env` (Panopto server + OAuth client + service
account, Canvas URL + token, DB), then run **`python discover.py`** — it prints
the exact values to copy into `.env`:

- **`VERBIT_PROVIDER_ID`** and **`REPLACEABLE_PROVIDER_IDS`** — from the printed
  caption-provider list (your Verbit id, and the "Automatic Machine Captions" id).
- **`PANOPTO_LTI_TOOL_ID`** — the printed Canvas Panopto tool id.
- **`PANOPTO_USERS_FOLDER_ID` / `PANOPTO_PERSONAL_FOLDER_PREFIX`** — printed if
  detectable, else follow the manual note it prints.
- **`PANOPTO_CANVAS_PROVIDER`** — System → Identity Providers (often `canvasprod`).

## Usage

```bash
python preflight.py                        # connectivity check
python main.py --dry-run                   # report what WOULD change (no writes)
python main.py --apply                     # enable tabs + set Verbit on existing folders
python main.py --dry-run --count-sessions  # size existing-video backfill

# Optional one-time folder pre-creation (needs Playwright + Act-as permission):
python provisioner.py --course <id> --headed   # validate one course, visibly
python provisioner.py                          # all unprovisioned courses (parallel)

python verify.py                           # read-only audit -> output/verification.csv
```

Run `main.py --apply` nightly (see `run_pipeline.ps1` + Windows Task Scheduler,
or cron). It's idempotent and caches which tabs are already enabled, so repeat
runs are fast.

## Safety

- **Accessibility-safe caption policy.** A folder is only changed if it has no
  provider or is on basic Automatic Machine Captions. Folders on human-caption /
  accommodation providers are **never overwritten**.
- **Dry-run makes no writes.** Only `--apply` changes anything; caches persist
  only in apply mode.
- **Rate-limited and resilient** so unattended runs don't fail or exceed the API.

## Companion admin step

Ask Panopto to enable the **site-wide "default new folders to <your provider>"**
setting. Then every *future* folder inherits Verbit automatically, and this tool
just covers folders that already exist — the two together give full coverage.

## Files

```
main.py            CLI for the daily pipeline (--dry-run / --apply / --count-sessions)
pipeline.py        orchestration: tabs + course/personal folder Verbit, CSV output
provisioner.py     one-time bulk folder provisioning via Act-as + headless browser
verify.py          read-only audit of folder + Verbit coverage
discover.py        prints your tenant-specific ids for .env (run during setup)
db_source.py       course/instructor query from the prov_* provisioning DB
canvas_client.py   Canvas Tabs API
panopto_client.py  Panopto REST (OAuth2) + SOAP (v4.6 external-context lookups)
config.py          env loader        logsetup.py  logging        state.py  tab cache
preflight.py       connectivity check
run_pipeline.ps1   scheduled-run wrapper (Windows)
.env.example       config template (copy to .env — never commit .env)
```

## Security

`.env` (real credentials), `output/` (institutional data + logs), and the
virtualenv are git-ignored. Never commit `.env`. No secrets are stored in code —
everything sensitive is read from environment variables.

## License

MIT — see [LICENSE](LICENSE).
