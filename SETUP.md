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

## 4. Database access

The tool reads course/instructor data from your Panopto→Canvas provisioning DB
(the `prov_courses`, `prov_terms`, `prov_enrollments`, `prov_users`,
`prov_sections` tables). Get read-only credentials and set:

```
DB_HOST=...
DB_PORT=3306
DB_NAME=...
DB_USER=...
DB_PASSWORD=...
```

If your schema differs, adjust the SQL in `db_source.py`.

---

## 5. Discover the remaining values (automatic)

With everything above set, run:

```bash
python discover.py
```

It prints the exact values to paste into `.env`:

- **`VERBIT_PROVIDER_ID`** — from the printed caption-provider list, copy the Id
  of your Verbit provider (e.g. "Verbit Unlimited").
- **`REPLACEABLE_PROVIDER_IDS`** — copy the Id of **"Automatic Machine Captions"**
  from the same list (empty folders are always replaceable; this also upgrades
  ASR-only folders). Leave blank to only touch empty folders.
- **`PANOPTO_LTI_TOOL_ID`** — the printed Panopto tool id (only needed for
  `provisioner.py`).
- **`PANOPTO_USERS_FOLDER_ID` / `PANOPTO_PERSONAL_FOLDER_PREFIX`** — printed if
  auto-detected; otherwise follow the manual note it prints (open any user's
  "My Recordings" folder: the parent is "Users" and the folder is named
  `<prefix>\<login_id>`).
- **`PANOPTO_CANVAS_PROVIDER`** — System → Identity Providers → your Canvas
  provider's Instance Name (commonly `canvasprod`).

> **How to read a caption-provider line:** `discover.py` prints each provider as
> `[ENABLED] Verbit Unlimited (Verbit Standard) -> a1b2c3d4-0000-...`. The part
> after `->` is the Id you paste into `.env`.

---

## 6. Verify connectivity

```bash
python preflight.py
```

All three checks (DB / Canvas / Panopto) should say **PASS**. Fix any blanks and
re-run.

---

## 7. Run it

```bash
python main.py --dry-run           # report what WOULD change, no writes
python main.py --apply             # enable tabs + set Verbit on existing folders
python verify.py                   # audit: output/verification.csv
```

Optional one-time folder pre-creation (needs Playwright + Act-as permission):

```bash
pip install playwright && python -m playwright install chromium
python provisioner.py --course <a_canvas_course_id> --headed   # watch one
python provisioner.py                                          # all, parallel
```

Then schedule `python main.py --apply` nightly (see `run_pipeline.ps1` for
Windows Task Scheduler, or use cron).

---

## Recommended companion step

Ask Panopto to enable the site-wide **"default new folders to <your provider>"**
setting. That makes every *future* folder inherit your caption provider
automatically; this tool then only has to cover folders that already exist.
