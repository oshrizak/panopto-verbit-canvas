"""Panopto client.

Validated against a hosted Panopto tenant (<school>.hosted.panopto.com):

  * REST (OAuth2 bearer, password grant) - personal-folder search, folder reads.
  * SOAP (PublicAPI 4.6, legacy AuthenticationInfo) - lookup of LMS-provisioned
    folders by their Canvas external context. Findings that drove this design:
      - LMS-provisioned folders store the Canvas link as an *external context*
        (`canvasprod\\<canvas_course_id>`), NOT the folder's ExternalId field.
        So we use GetAllFoldersWithExternalContextByExternalId, which only
        exists in API v4.6 (not 4.2).
      - SOAP rejects OAuth2 bearer tokens (HTTP 403). It authenticates via the
        AuthenticationInfo object (UserKey + Password) carried in the SOAP body.
      - The WSDL must be fetched anonymously (bearer on the WSDL request 403s),
        so the SOAP transport carries no auth header.

Caption provider settings are intentionally NOT written here (no public API to
set a folder's default provider). The pipeline reads caption state best-effort
and emits a worklist for Panopto to bulk-apply. See README.
"""
import http.client
import logging
import requests
import time

import zeep
from zeep.transports import Transport

import config

# Some Panopto SOAP responses (large folder-lookup batches) exceed Python's
# default 100-header parse cap, which raises "got more than 100 headers" and
# aborts the connection. Raise the cap so those responses parse cleanly.
http.client._MAXHEADERS = 1000

log = logging.getLogger("pipeline")

REST_TIMEOUT = 30
SOAP_API_VERSION = "4.6"   # external-context folder methods require >= 4.6
PUBLICAPI_V40_NS = ("{http://schemas.datacontract.org/2004/07/"
                    "Panopto.Server.Services.PublicAPI.V40}")

# Panopto REST enforces a hard limit of 5 requests/second (HTTP 429 otherwise).
# We throttle below that and retry on 429 with backoff.
REST_MIN_INTERVAL = 0.25   # ~4 req/sec, safely under the 5/sec cap
REST_MAX_RETRIES = 6


class PanoptoClient:
    def __init__(self):
        self.server = config.PANOPTO_SERVER
        self._token = None
        self._soap = {}            # service-name -> zeep.Client cache
        self._last_rest = 0.0      # for client-side rate limiting

        self.rest = requests.Session()

    def _rest(self, method, url, **kw):
        """Rate-limited REST call: stays under Panopto's 5/sec cap, retries on
        429 (honoring Retry-After) and on transient network errors (dropped
        connections, timeouts). Returns the final response."""
        kw.setdefault("timeout", REST_TIMEOUT)
        r = None
        for attempt in range(REST_MAX_RETRIES):
            wait = REST_MIN_INTERVAL - (time.monotonic() - self._last_rest)
            if wait > 0:
                time.sleep(wait)
            self._last_rest = time.monotonic()
            try:
                r = self.rest.request(method, url, **kw)
            except requests.RequestException as e:
                if attempt == REST_MAX_RETRIES - 1:
                    raise
                log.warning("REST %s transient error (retrying): %s", url, e)
                time.sleep(min(2 ** attempt, 10))
                continue
            if r.status_code == 429:
                ra = r.headers.get("Retry-After")
                time.sleep(float(ra) if ra else min(2 ** attempt, 10))
                continue
            return r
        return r

    # ---------------- REST / OAuth2 ----------------
    def _get_token(self):
        """Password grant (User Based Server Application). Client id/secret as
        HTTP Basic; username/password are the local service account."""
        if self._token:
            return self._token
        url = f"https://{self.server}/Panopto/oauth2/connect/token"
        data = {
            "grant_type": "password",
            "username": config.PANOPTO_USERNAME,
            "password": config.PANOPTO_PASSWORD,
            "scope": "api",
        }
        r = None
        for attempt in range(REST_MAX_RETRIES):
            try:
                r = requests.post(
                    url, data=data, timeout=REST_TIMEOUT,
                    auth=(config.PANOPTO_CLIENT_ID, config.PANOPTO_CLIENT_SECRET))
            except requests.RequestException as e:
                if attempt == REST_MAX_RETRIES - 1:
                    raise
                log.warning("token fetch transient error (retrying): %s", e)
                time.sleep(min(2 ** attempt, 10))
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < REST_MAX_RETRIES - 1:
                time.sleep(min(2 ** attempt, 10))
                continue
            break
        r.raise_for_status()
        self._token = r.json()["access_token"]
        self.rest.headers["Authorization"] = f"Bearer {self._token}"
        return self._token

    def find_personal_folder(self, user_email):
        """Best-effort lookup of a user's 'My Recordings' personal folder via
        REST folder search. Returns a folder dict or None."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/folders/search"
        r = self._rest("GET", url, params={"searchQuery": user_email, "maxResults": 10})
        if r.status_code == 404:
            return None
        r.raise_for_status()
        body = r.json()
        results = body.get("Results", []) or body.get("results", [])
        for f in results:
            if f.get("IsPersonalFolder") or "my folder" in (f.get("Name", "").lower()):
                return f
        return results[0] if results else None

    def list_caption_providers(self):
        """All caption providers configured on the site (id, name, enabled)."""
        self._get_token()
        r = self._rest("GET", f"https://{self.server}/Panopto/api/v1/captionProviders")
        r.raise_for_status()
        return r.json()

    def get_folder_caption_provider(self, folder_id):
        """Read a folder's automatic caption provider.
        Returns (provider_id, provider_name). (None, None) means no provider is
        selected on the folder; (None, '__error__') means the read failed."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/folders/{folder_id}/settings"
        try:
            r = self._rest("GET", url)
        except requests.RequestException:
            return (None, "__error__")
        if r.status_code == 404:
            return (None, None)          # no provider selected for this folder
        if r.status_code != 200:
            return (None, "__error__")
        d = r.json()
        return (d.get("AutomaticCaptionProviderId"),
                d.get("AutomaticCaptionProviderName"))

    def set_folder_caption_provider(self, folder_id, provider_id):
        """Set a folder's automatic caption provider. Returns the new provider
        name. This is a WRITE — callers must gate it behind --apply."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/folders/{folder_id}/settings"
        r = self._rest("PUT", url, json={"AutomaticCaptionProviderId": provider_id})
        r.raise_for_status()
        return r.json().get("AutomaticCaptionProviderName")

    def get_folder_session_count(self, folder_id, cap=250):
        """Count videos in a folder (proxy for how much existing content would
        need caption backfill). Returns an int, or e.g. '250+' at the cap, or
        None on error. One capped page call (no total-count field exists)."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/folders/{folder_id}/sessions"
        try:
            r = self._rest("GET", url, params={"pageNumber": 0, "maxResults": cap})
        except requests.RequestException:
            return None
        if r.status_code != 200:
            return None
        n = len(r.json().get("Results") or [])
        return f"{cap}+" if n >= cap else n

    def folder_is_empty(self, folder_id):
        """Cheap emptiness check (asks for a single session). Returns
        True/False, or None on error. Used to gate course-copy reconciliation
        so we only ever populate folders that hold no videos at all."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/folders/{folder_id}/sessions"
        try:
            r = self._rest("GET", url, params={"pageNumber": 0, "maxResults": 1})
        except requests.RequestException:
            return None
        if r.status_code != 200:
            return None
        return len(r.json().get("Results") or []) == 0

    def list_folder_sessions(self, folder_id, cap=1000, page_size=100):
        """List sessions in a folder as [{'Id':..., 'Name':...}], up to `cap`.
        Paged. Used to enumerate a source course's videos before copying."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/folders/{folder_id}/sessions"
        out = []
        page = 0
        while len(out) < cap:
            try:
                r = self._rest("GET", url,
                               params={"pageNumber": page, "maxResults": page_size})
            except requests.RequestException:
                break
            if r.status_code != 200:
                break
            results = r.json().get("Results") or []
            if not results:
                break
            for s in results:
                out.append({"Id": s.get("Id"), "Name": s.get("Name")})
            if len(results) < page_size:
                break
            page += 1
        return out[:cap]

    def copy_session(self, session_id, dest_folder_id, name, copy_type="reference"):
        """Copy one session into another folder via /sessioncopy. copy_type is
        'reference' (shares media, keeps captions, no extra storage) or 'full'.
        Owner is preserved when the site's 'Video Copy Requester is New Owner'
        setting is False. Returns the new session id. WRITE — gate behind
        --apply. Raises on HTTP error so the caller can record the failure."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/sessions/{session_id}/sessioncopy"
        r = self._rest("POST", url, json={
            "CopyType": copy_type, "Name": name, "FolderId": dest_folder_id})
        r.raise_for_status()
        d = r.json() if r.content else {}
        return d.get("NewSessionId")

    def get_session_creator(self, session_id):
        """Return a session's creator username (CreatedBy.Username), or None.
        The folder listing omits CreatedBy, so this is a per-session call. Used
        for best-effort audit of who created a video before it's copied. Note
        the creator is often a service/automation account for scheduled or
        Zoom-imported content, so treat a non-instructor creator as a flag to
        review, not proof the video isn't the instructor's."""
        self._get_token()
        url = f"https://{self.server}/Panopto/api/v1/sessions/{session_id}"
        try:
            r = self._rest("GET", url)
        except requests.RequestException:
            return None
        if r.status_code != 200:
            return None
        cb = r.json().get("CreatedBy") or {}
        return cb.get("Username")

    # ---------------- SOAP ----------------
    def _soap_client(self, service):
        """zeep client over the 4.6 PublicAPI. WSDL is fetched ANONYMOUSLY
        (bearer on the WSDL request returns 403); operations authenticate via
        the AuthenticationInfo object, not an HTTP header."""
        if service in self._soap:
            return self._soap[service]
        wsdl = (f"https://{self.server}/Panopto/PublicAPI/"
                f"{SOAP_API_VERSION}/{service}.svc?singleWsdl")
        # Fresh connection per call (no keep-alive) so a corrupted/slow response
        # never leaves a bad connection to be reused on the next call.
        session = requests.Session()
        session.headers["Connection"] = "close"
        transport = Transport(timeout=REST_TIMEOUT, session=session)
        self._soap[service] = zeep.Client(wsdl=wsdl, transport=transport)
        return self._soap[service]

    def _auth_info(self, client):
        """Legacy AuthenticationInfo (UserKey + Password) carried in the SOAP
        body. UserKey for the internal service account is just its username."""
        AI = client.get_type(f"{PUBLICAPI_V40_NS}AuthenticationInfo")
        user_key = config.PANOPTO_SOAP_USERKEY or config.PANOPTO_USERNAME
        password = config.PANOPTO_SOAP_PASSWORD or config.PANOPTO_PASSWORD
        return AI(UserKey=user_key, Password=password)

    def _soap_retry(self, fn, *args, **kwargs):
        """Call a zeep service method, retrying transient network errors
        (dropped connections, timeouts). SOAP Faults are not retried — they're
        real server-side errors — and are re-raised for the caller to handle."""
        for attempt in range(4):
            try:
                return fn(*args, **kwargs)
            except zeep.exceptions.Fault:
                raise
            except Exception as e:  # noqa: BLE001 - transient transport errors
                if attempt == 3:
                    log.warning("SOAP transient error after retries: %s", e)
                    raise
                time.sleep(2 ** attempt)

    def get_course_folder_by_external_id(self, canvas_course_id):
        """Return the LMS-provisioned Panopto folder for a Canvas course, or
        None if it isn't provisioned yet. Looks up the external context
        `<provider>\\<canvas_course_id>` via the 4.6 API.

        Returns a zeep Folder object (has .Id, .Name, .ExternalIds) or None,
        or {"_error": ...} on a SOAP fault.
        """
        client = self._soap_client("SessionManagement")
        auth = self._auth_info(client)
        providers = [config.PANOPTO_CANVAS_PROVIDER] if config.PANOPTO_CANVAS_PROVIDER else []
        try:
            result = client.service.GetAllFoldersWithExternalContextByExternalId(
                auth=auth,
                folderExternalIds=[str(canvas_course_id)],
                providerNames=providers,
            )
        except zeep.exceptions.Fault as e:
            return {"_error": str(e)}
        if not result:
            return None
        # zeep returns a list of FolderWithExternalContext.
        items = result if isinstance(result, list) else getattr(
            result, "Folder", result)
        return items[0] if items else None

    def build_course_folder_index(self, canvas_course_ids, chunk=100):
        """Batch-lookup provisioned course folders by Canvas external id.
        Returns {canvas_course_id(str): folder}. Batches ids per SOAP call — 100
        keeps each response small/fast/reliable (a 400-id batch that matches
        hundreds of folders returns a huge response that can drop the connection).

        NOTE: the id array must be built as an explicit ArrayOfstring — passing a
        bare Python list makes zeep send only the first id.
        """
        client = self._soap_client("SessionManagement")
        auth = self._auth_info(client)
        AoS = client.get_type(
            "{http://schemas.microsoft.com/2003/10/Serialization/Arrays}ArrayOfstring")
        providers = [config.PANOPTO_CANVAS_PROVIDER] if config.PANOPTO_CANVAS_PROVIDER else []
        ids = [str(x) for x in canvas_course_ids]
        index = {}
        for i in range(0, len(ids), chunk):
            batch = ids[i:i + chunk]
            try:
                res = self._soap_retry(
                    client.service.GetAllFoldersWithExternalContextByExternalId,
                    auth=auth, folderExternalIds=AoS(string=batch),
                    providerNames=providers)
            except Exception:  # noqa: BLE001 - skip a chunk rather than crash the run
                log.warning("course-folder chunk %d skipped after retries", i // chunk)
                continue
            for f in (res or []):
                exts = getattr(f, "ExternalIds", None)
                vals = getattr(exts, "string", None) if exts else None
                for v in (vals or []):
                    index[v.split("\\")[-1]] = f
        return index

    def build_personal_folder_index(self):
        """Enumerate personal ('My Recordings') folders under the Users parent
        and return {folder_name_lower: folder_id}. Each is named
        "<prefix><login_id>", so a teacher's folder is looked up by that key.
        One-time paged enumeration (much faster than per-user search)."""
        if not config.PANOPTO_USERS_FOLDER_ID:
            return {}
        client = self._soap_client("SessionManagement")
        auth = self._auth_info(client)
        LR = client.get_type(f"{PUBLICAPI_V40_NS}ListFoldersRequest")
        Pg = client.get_type(f"{PUBLICAPI_V40_NS}Pagination")
        index = {}
        page = 0
        while True:
            req = LR(Pagination=Pg(MaxNumberResults=100, PageNumber=page),
                     ParentFolderId=config.PANOPTO_USERS_FOLDER_ID)
            res = self._soap_retry(client.service.GetFoldersList,
                                   auth=auth, request=req, searchQuery=None)
            folders = getattr(getattr(res, "Results", None), "Folder", None) or []
            for f in folders:
                index[(f.Name or "").lower()] = f.Id
            total = getattr(res, "TotalNumberResults", 0) or 0
            if not folders or len(index) >= total:
                break
            page += 1
        return index

    def personal_folder_for_login(self, index, login_id):
        """Look up a teacher's personal folder id from the prebuilt index."""
        key = (config.PANOPTO_PERSONAL_FOLDER_PREFIX + login_id).lower()
        return index.get(key)
