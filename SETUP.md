# Setup guide

Step-by-step, assuming no prior familiarity with the Panopto/Canvas APIs.
Do the steps in order. By the end you'll have a filled-in `.env` and a working
`python preflight.py`.

---

## 0. Install

```bash
python -m venv .venv
# Windows:  .\.venv\Scripts\Activate.ps1      macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # you'll edit .env as you go
```

---

## 1. Create a Panopto OAuth API client

Panopto admin → **System → API Clients → New** (or `.../Pages/Admin/OauthClients/List.aspx`).

- **Client Name:** anything (e.g. `caption-automation`)
- **Client Type:** **User Based Server Application** ← important (enables the
  unattended password grant)
- **CORS Origin URL:** `https://localhost`
- Leave the other URLs blank → **Create**

Copy the **Client ID** and **Client Secret** into `.env`:

```
PANOPTO_CLIENT_ID=...
PANOPTO_CLIENT_SECRET=...
PANOPTO_SERVER=yourschool.hosted.panopto.com     # no https://
```

---

## 2. Create a Panopto service account (local password)

The password grant needs an account Panopto can authenticate directly. If your
Panopto uses SSO, your normal admin account is SSO-only and **won't work** — so
make a dedicated local account.

Panopto admin → **System → Users → New**:

- **Username:** a plain name with **no** provider prefix (e.g. `svc-captions`) —
  a plain username creates a *local* Panopto account, not an SSO one.
- **Email / name:** fill in (an address you control)
- **Password:** choose **Specify a password**, set a strong one
- Create, then give the account the **Administrator** role.

**First sign-in (clears the forced password reset):** if SSO auto-redirects you,
use the local-login bypass URL — the Identity Providers page shows it, typically:

```
https://yourschool.hosted.panopto.com/Panopto/Pages/Auth/Login.aspx?support=true
```

Sign in as the service account, complete the forced password change + security
question, then put the final credentials in `.env`:

```
PANOPTO_USERNAME=svc-captions
PANOPTO_PASSWORD=...
```

Leave `PANOPTO_SOAP_USERKEY` / `PANOPTO_SOAP_PASSWORD` blank — SOAP reuses the
username/password above.

---

## 3. Canvas API token

In Canvas → **Account → Settings → New Access Token** (or use an admin-managed
token). For `provisioner.py` the token owner needs the **"Users - act as"**
permission.

```
CANVAS_BASE_URL=https://yourschool.instructure.com
CANVAS_API_TOKEN=...
```

---

## 4. Course source

The pipeline needs the list of current-term courses and their instructors.
Pick one:

**Canvas API (default, nothing extra to set up).** The admin token from step 3
is enough:

```
COURSE_SOURCE=canvas
CANVAS_ACCOUNT_ID=self        # or a sub-account id to narrow the scope
CANVAS_TERM_IDS=              # blank = every term ending today or later
```

Terms with no end date (Canvas's "Default Term", sandbox terms) are skipped
unless you list them in `CANVAS_TERM_IDS`; `discover.py` prints the terms it
would select.

**Provisioning database.** If your campus keeps Panopto's Canvas provisioning
data in MariaDB/MySQL (the `prov_courses`, `prov_terms`, `prov_enrollments`,
`prov_users`, `prov_sections` tables), read-only credentials make the nightly
run faster on very large tenants:

```
COURSE_SOURCE=db
DB_HOST=...
DB_PORT=3306
DB_NAME=...
DB_USER=...
DB_PASSWORD=...
```

If your schema differs, adjust the SQL in `db_source.py`; nothing else reads
the database.

---

## 5. Discover the remaining values (automatic)

With everything above set, run:

```bash
python discover.py
```

It prints the exact values to paste into `.env`:

- **`VERBIT_PROVIDER_ID`** — from the printed caption-provider list, copy the Id
  of the provider every folder should default to (e.g. "Automatic Captions
  (Verbit Captivate)").
- **`REPLACEABLE_PROVIDER_IDS`** — copy the Ids that are safe to overwrite:
  **"Automatic Machine Captions"** and any retired Verbit tier (empty folders
  are always replaceable; this also upgrades ASR-only folders). Leave blank to
  only touch empty folders. Never list human / accommodation providers.
- **`PANOPTO_LTI_TOOL_ID`** — the printed Panopto tool id (only needed for
  `provisioner.py`).
- **`PANOPTO_USERS_FOLDER_ID` / `PANOPTO_PERSONAL_FOLDER_PREFIX`** — printed if
  auto-detected; otherwise follow the manual note it prints (open any user's
  "My Recordings" folder: the parent is "Users" and the folder is named
  `<prefix>\<login_id>`).
- **`PANOPTO_CANVAS_PROVIDER`** — System → Identity Providers → your Canvas
  provider's Instance Name (commonly `canvasprod`).
- **`CANVAS_ACCOUNT_ID` / `CANVAS_TERM_IDS`** — the root account id and the
  terms the Canvas source would select (only matters with `COURSE_SOURCE=canvas`).

Then `python audit.py providers` shows how the pipeline will treat every
caption provider on your site (TARGET / replaceable / PROTECTED), and, if you
have an audio-description provider, `python ad_sweep.py --list-providers`
prints its `VERBIT_AD_PROVIDER_INSTANCE_ID`. Leave that blank to run without AD.

> **How to read a caption-provider line:** `discover.py` prints each provider as
> `[ENABLED] Verbit Unlimited (Verbit Standard) -> a1b2c3d4-0000-...`. The part
> after `->` is the Id you paste into `.env`.

---

## 6. Verify connectivity

```bash
python preflight.py
```

All three checks (course source / Canvas / Panopto) should say **PASS**. Fix
any blanks and re-run.

---

## 7. Run it

```bash
python main.py --dry-run           # report what WOULD change, no writes
python main.py --apply             # enable tabs + set captions on existing folders
python audit.py coverage           # audit: output/coverage.csv
```

Folder creation for courses that have no Panopto folder yet (needs Playwright
+ the Act-as permission):

```bash
python -m playwright install chromium
python provisioner.py --course <a_canvas_course_id> --headed   # watch one
python provisioner.py                                          # all, parallel
```

Audio description (optional; skip if `VERBIT_AD_PROVIDER_INSTANCE_ID` is blank):

```bash
python folder_defaults.py          # dry run: which folders need the AD default
python ad_sweep.py                 # dry run: how many videos would get AD
```

Then schedule the nightly runner: `run_pipeline.ps1` for Windows Task Scheduler
(see `DEPLOY-windows-server.md`) or `run_pipeline.sh` from cron.

---

## Recommended companion step

Ask Panopto to enable the site-wide **"default new folders to <your provider>"**
setting. That makes every *future* folder inherit your caption provider
automatically; this tool then only has to cover folders that already exist.
