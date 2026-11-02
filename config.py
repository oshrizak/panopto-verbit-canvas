"""Central config, loaded from environment / .env.

Nothing in this file is specific to one campus. Every tenant-specific value
(provider GUIDs, folder ids, membership-provider prefixes) comes from .env;
`python discover.py` and `python audit.py providers` print the values for
your Panopto site. See SETUP.md.
"""
import os
from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


def _set(name: str, default: str = "") -> set:
    return set(p.strip() for p in os.getenv(name, default).split(",") if p.strip())


def _req(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise RuntimeError(f"Missing required env var: {name}")
    return v


def require_caption_provider():
    """Called by every script that writes a caption provider. Fails fast with
    a pointer to the discovery command instead of writing a blank GUID."""
    if not VERBIT_PROVIDER_ID:
        raise RuntimeError(
            "VERBIT_PROVIDER_ID is not set in .env. Run `python audit.py providers` "
            "and copy the GUID of the caption provider folders should default to.")


# --- Course / instructor source --------------------------------------------
# "canvas" (default): read current-term courses and teachers straight from the
#   Canvas REST API. Works on any campus; needs only CANVAS_API_TOKEN.
# "db": read from a MariaDB/MySQL provisioning database with the prov_*
#   tables (prov_courses, prov_terms, prov_enrollments, prov_users,
#   prov_sections). Faster for very large tenants; needs the DB_* values.
COURSE_SOURCE = os.getenv("COURSE_SOURCE", "canvas").strip().lower() or "canvas"
COURSE_LIMIT = os.getenv("COURSE_LIMIT", "").strip() or None

# --- DB (COURSE_SOURCE=db only) ---
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_NAME = os.getenv("DB_NAME", "")
DB_USER = os.getenv("DB_USER", "")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")

# --- Canvas ---
CANVAS_BASE_URL = os.getenv("CANVAS_BASE_URL", "").rstrip("/")
CANVAS_API_TOKEN = os.getenv("CANVAS_API_TOKEN", "")
CANVAS_PANOPTO_TAB_LABEL = os.getenv("CANVAS_PANOPTO_TAB_LABEL", "Panopto Video")
# Root account (or sub-account) whose courses are in scope when
# COURSE_SOURCE=canvas. "self" = the token owner's root account.
CANVAS_ACCOUNT_ID = os.getenv("CANVAS_ACCOUNT_ID", "self").strip() or "self"
# Enrollment types that count as "teacher of record" (Canvas base roles).
CANVAS_TEACHER_ROLES = _set("CANVAS_TEACHER_ROLES", "TeacherEnrollment")
# Optional: restrict to these Canvas term ids (comma-separated). Blank = every
# term whose end date is today or later (self-advancing, the nightly default).
CANVAS_TERM_IDS = _set("CANVAS_TERM_IDS")

# --- Panopto ---
PANOPTO_SERVER = os.getenv("PANOPTO_SERVER", "")
PANOPTO_CLIENT_ID = os.getenv("PANOPTO_CLIENT_ID", "")
PANOPTO_CLIENT_SECRET = os.getenv("PANOPTO_CLIENT_SECRET", "")
PANOPTO_USERNAME = os.getenv("PANOPTO_USERNAME", "")
PANOPTO_PASSWORD = os.getenv("PANOPTO_PASSWORD", "")
PANOPTO_SOAP_USERKEY = os.getenv("PANOPTO_SOAP_USERKEY", "")
PANOPTO_SOAP_PASSWORD = os.getenv("PANOPTO_SOAP_PASSWORD", "")
PANOPTO_EXTERNAL_ID_FORMAT = os.getenv("PANOPTO_EXTERNAL_ID_FORMAT", "{canvas_course_id}")
# Instance name of the Canvas identity provider in Panopto
# (System > Identity Providers). Commonly "canvasprod"; blank = any provider.
PANOPTO_CANVAS_PROVIDER = os.getenv("PANOPTO_CANVAS_PROVIDER", "")

# Personal ("My Recordings") folders live under this parent folder, each named
# "<prefix><login_id>" (e.g. "sso\\jdoe"). The prefix is your campus SSO
# membership provider's instance name plus a backslash. Both are printed by
# discover.py. Leave PANOPTO_USERS_FOLDER_ID blank to skip personal folders.
PANOPTO_USERS_FOLDER_ID = os.getenv("PANOPTO_USERS_FOLDER_ID", "")
PANOPTO_PERSONAL_FOLDER_PREFIX = os.getenv("PANOPTO_PERSONAL_FOLDER_PREFIX", "")

# Canvas external-tool id for the Panopto LTI tool (Account > Settings > Apps,
# or /api/v1/accounts/<id>/external_tools). Used only by provisioner.py.
PANOPTO_LTI_TOOL_ID = os.getenv("PANOPTO_LTI_TOOL_ID", "")

# --- Captions ---
# The caption provider every course / personal folder should default to. The
# GUID is tenant-specific: copy it from `python audit.py providers`.
VERBIT_PROVIDER_NAME = os.getenv("VERBIT_PROVIDER_NAME", "Automatic Captions (Verbit Captivate)")
VERBIT_PROVIDER_ID = os.getenv("VERBIT_PROVIDER_ID", "").strip()

# Providers that are safe to overwrite with VERBIT_PROVIDER_ID. A folder with
# NO provider (empty) is always replaceable. Human-caption / accommodation /
# AST providers must NOT be listed here, so the pipeline leaves them untouched.
REPLACEABLE_PROVIDER_IDS = _set("REPLACEABLE_PROVIDER_IDS")

# --- Course-copy reconciliation ---
# Safety net for Panopto's native "Course Copy V2". When a Canvas course is
# copied but its Panopto folder was pre-provisioned (so the native copy-on-
# provision never fired), this finds the source course via the Canvas Content
# Migrations API and reference-copies its videos into the empty destination
# folder. Only ever writes into folders that are completely EMPTY, so it can't
# duplicate content the native feature already copied.
COURSE_COPY_RECONCILE = _bool("COURSE_COPY_RECONCILE", "true")
# "reference" = share the underlying media (no extra storage, captions carry
# over — matches Course Copy V2). "full" = independent duplicate (uses storage).
COURSE_COPY_TYPE = os.getenv("COURSE_COPY_TYPE", "reference").strip() or "reference"
# Safety cap on how many videos to copy into a single folder per run.
COURSE_COPY_MAX_SESSIONS = int(os.getenv("COURSE_COPY_MAX_SESSIONS", "1000"))
# Only copy when the destination course's instructor is also a teacher-of-record
# on the SOURCE course (confirms the videos are that instructor's own content).
# If the match can't be confirmed, the copy is skipped and flagged for review.
COURSE_COPY_REQUIRE_INSTRUCTOR_MATCH = _bool("COURSE_COPY_REQUIRE_INSTRUCTOR_MATCH", "true")

# --- Audio Description (Verbit, via Panopto's bulk accessibility API) ---
# Optional. Leave VERBIT_AD_PROVIDER_INSTANCE_ID blank if your Panopto site
# has no audio-description provider; folder_defaults.py and ad_sweep.py then
# log "disabled" and exit 0 so the nightly runner keeps working.
# AD is requested per-session via /api/v1/accessibility/bulk/{preview,schedule}.
# The GUID identifies the provider; the INSTANCE_ID (integer) is what the
# schedule endpoint requires (`python ad_sweep.py --list-providers` prints it).
VERBIT_AD_PROVIDER_NAME = os.getenv("VERBIT_AD_PROVIDER_NAME", "Audio Description - AI Extended")
VERBIT_AD_PROVIDER_ID = os.getenv("VERBIT_AD_PROVIDER_ID", "").strip()
_ad_inst = os.getenv("VERBIT_AD_PROVIDER_INSTANCE_ID", "").strip()
VERBIT_AD_PROVIDER_INSTANCE_ID = int(_ad_inst) if _ad_inst.isdigit() else None
AD_ENABLED = _bool("AD_ENABLED", "true") and VERBIT_AD_PROVIDER_INSTANCE_ID is not None

# --- ad_sweep.py guard rails ---
# Panopto flags a session "Eligible" for AD again as soon as a provider request
# errors, so the sweep keeps its own ledger of attempts
# (output/state/ad_sweep_attempts.json). A session is ordered at most
# MAX_ATTEMPTS times and never sooner than RETRY_DAYS after the previous
# attempt; anything shorter than MIN_SECONDS is never ordered (mic checks,
# test clips). All three can be overridden in .env.
AD_SWEEP_MAX_ATTEMPTS = int(os.getenv("AD_SWEEP_MAX_ATTEMPTS", "2"))
AD_SWEEP_RETRY_DAYS = int(os.getenv("AD_SWEEP_RETRY_DAYS", "7"))
AD_SWEEP_MIN_SECONDS = int(os.getenv("AD_SWEEP_MIN_SECONDS", "60"))

# --- Folder defaults (folder_defaults.py) ---
# Meeting Import default: "only if the meeting host has import enabled"
# (Panopto's own default). Set false to leave the Meeting Import setting alone.
FOLDER_DEFAULTS_MEETING_IMPORT = _bool("FOLDER_DEFAULTS_MEETING_IMPORT", "true")

# --- Zoom faculty group sync (zoom_group_sync.py) ---
# Optional. Keeps the internal Panopto group that the Zoom integration is
# allowed to import recordings for in step with current-term teachers of
# record. Set ZOOM_FACULTY_SYNC=false (or leave the group name blank) to skip.
# Found by name unless ZOOM_FACULTY_GROUP_ID pins the GUID. Faculty accounts
# are "<prefix><login_id>" (default: the personal-folder prefix). Removal of
# members is off unless ZOOM_FACULTY_REMOVE=true or --remove, and only ever
# affects members the sync added itself; ZOOM_FACULTY_KEEP is a comma-separated
# list of logins that are never removed.
ZOOM_FACULTY_SYNC = _bool("ZOOM_FACULTY_SYNC", "false")
ZOOM_FACULTY_GROUP_NAME = os.getenv("ZOOM_FACULTY_GROUP_NAME", "Zoom Faculty")
ZOOM_FACULTY_GROUP_ID = os.getenv("ZOOM_FACULTY_GROUP_ID", "").strip()
ZOOM_FACULTY_USER_PREFIX = os.getenv("ZOOM_FACULTY_USER_PREFIX", "") or PANOPTO_PERSONAL_FOLDER_PREFIX
ZOOM_FACULTY_REMOVE = _bool("ZOOM_FACULTY_REMOVE", "false")
ZOOM_FACULTY_KEEP = set(l.lower() for l in _set("ZOOM_FACULTY_KEEP"))
