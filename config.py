"""Central config, loaded from environment / .env."""
import os
from dotenv import load_dotenv

load_dotenv()


def _req(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise RuntimeError(f"Missing required env var: {name}")
    return v


# --- DB ---
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_NAME = os.getenv("DB_NAME", "")
DB_USER = os.getenv("DB_USER", "")
DB_PASSWORD = os.getenv("DB_PASSWORD", "")
COURSE_LIMIT = os.getenv("COURSE_LIMIT", "").strip() or None

# --- Canvas ---
CANVAS_BASE_URL = os.getenv("CANVAS_BASE_URL", "").rstrip("/")
CANVAS_API_TOKEN = os.getenv("CANVAS_API_TOKEN", "")
CANVAS_PANOPTO_TAB_LABEL = os.getenv("CANVAS_PANOPTO_TAB_LABEL", "Panopto Video")

# --- Panopto ---
PANOPTO_SERVER = os.getenv("PANOPTO_SERVER", "")
PANOPTO_CLIENT_ID = os.getenv("PANOPTO_CLIENT_ID", "")
PANOPTO_CLIENT_SECRET = os.getenv("PANOPTO_CLIENT_SECRET", "")
PANOPTO_USERNAME = os.getenv("PANOPTO_USERNAME", "")
PANOPTO_PASSWORD = os.getenv("PANOPTO_PASSWORD", "")
PANOPTO_SOAP_USERKEY = os.getenv("PANOPTO_SOAP_USERKEY", "")
PANOPTO_SOAP_PASSWORD = os.getenv("PANOPTO_SOAP_PASSWORD", "")
PANOPTO_EXTERNAL_ID_FORMAT = os.getenv("PANOPTO_EXTERNAL_ID_FORMAT", "{canvas_course_id}")
PANOPTO_CANVAS_PROVIDER = os.getenv("PANOPTO_CANVAS_PROVIDER", "")

# Personal ("My Recordings") folders live under this parent folder, each named
# "<prefix><login_id>" (e.g. "adfs\jsmith"). Enumerated once and matched to each
# teacher's login_id from the DB. Find the Users folder id in its folder URL, and
# the prefix by opening one personal folder (it's your SSO membership provider).
PANOPTO_USERS_FOLDER_ID = os.getenv("PANOPTO_USERS_FOLDER_ID", "")
PANOPTO_PERSONAL_FOLDER_PREFIX = os.getenv("PANOPTO_PERSONAL_FOLDER_PREFIX", "")

# Canvas external-tool id for the Panopto LTI tool (Account > Settings > Apps,
# or /api/v1/accounts/<id>/external_tools). Used only by provisioner.py.
PANOPTO_LTI_TOOL_ID = os.getenv("PANOPTO_LTI_TOOL_ID", "")

# The caption provider to set. Get the exact name + id from
# GET /api/v1/captionProviders on your Panopto site and put the id in .env.
VERBIT_PROVIDER_NAME = os.getenv("VERBIT_PROVIDER_NAME", "Verbit Unlimited")
VERBIT_PROVIDER_ID = os.getenv("VERBIT_PROVIDER_ID", "")

# Provider ids that are safe to overwrite with the target provider. A folder with
# NO provider (empty) is always replaceable; add your "Automatic Machine Captions"
# provider id here (from GET /api/v1/captionProviders) to also upgrade ASR-only
# folders. Human-caption / accommodation providers are intentionally left out, so
# folders on those are never overwritten.
REPLACEABLE_PROVIDER_IDS = set(
    p.strip() for p in os.getenv("REPLACEABLE_PROVIDER_IDS", "").split(",") if p.strip()
)
