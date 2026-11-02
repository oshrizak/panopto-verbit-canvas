"""Canvas REST client. Only touches the Tabs API to surface / enable the
Panopto course-navigation tool. This is the one place the pipeline WRITES.

Tabs API: https://developerdocs.instructure.com/services/canvas/resources/tabs
"""
import time
import requests

import config


class CanvasClient:
    def __init__(self, base_url=None, token=None, panopto_label=None):
        self.base = (base_url or config.CANVAS_BASE_URL).rstrip("/")
        self.label = (panopto_label or config.CANVAS_PANOPTO_TAB_LABEL).lower()
        self.s = requests.Session()
        self.s.headers["Authorization"] = f"Bearer {token or config.CANVAS_API_TOKEN}"

    def _get(self, path, **kw):
        """GET with retry on Canvas throttling (403 'Rate Limit Exceeded' or
        429) and transient 5xx. `path` may be a full URL (pagination links)."""
        url = path if path.startswith("http") else f"{self.base}{path}"
        r = None
        for attempt in range(6):
            r = self.s.get(url, timeout=30, **kw)
            throttled = r.status_code == 429 or (
                r.status_code == 403 and "rate limit" in r.text.lower())
            if throttled or r.status_code in (500, 502, 503, 504):
                time.sleep(min(2 ** attempt, 20))
                continue
            r.raise_for_status()
            return r
        r.raise_for_status()
        return r

    def get_paged(self, path, params=None, per_page=100, unwrap=None):
        """Follow Canvas `Link: rel="next"` pagination; yields every item.
        `unwrap` names the key for endpoints that wrap their list in an
        object (e.g. /terms -> {"enrollment_terms": [...]})."""
        params = dict(params or {})
        params.setdefault("per_page", per_page)
        r = self._get(path, params=params)
        while True:
            body = r.json() or []
            if unwrap and isinstance(body, dict):
                body = body.get(unwrap) or []
            for item in body:
                yield item
            nxt = r.links.get("next", {}).get("url") if r.links else None
            if not nxt:
                return
            r = self._get(nxt)          # next URL already carries the params

    def get_json(self, path, params=None):
        return self._get(path, params=params).json()

    def list_tabs(self, canvas_course_id):
        """All course-nav tabs for a course."""
        r = self._get(f"/api/v1/courses/{canvas_course_id}/tabs")
        return r.json()

    def find_panopto_tab(self, canvas_course_id):
        """Return the Panopto tab dict, or None if the tool isn't on the course
        at all. A tab with hidden=True means installed-but-off."""
        for tab in self.list_tabs(canvas_course_id):
            label = (tab.get("label") or "").lower()
            if self.label in label or "panopto" in label:
                return tab
        return None

    def enable_panopto_tab(self, canvas_course_id, tab, dry_run=True):
        """Unhide the Panopto tab. Returns an action string for the report."""
        if tab is None:
            return "tool_not_present"          # nothing to unhide; needs LTI install
        if not tab.get("hidden"):
            return "already_enabled"
        if dry_run:
            return "would_enable"
        tab_id = tab["id"]
        r = self.s.put(
            f"{self.base}/api/v1/courses/{canvas_course_id}/tabs/{tab_id}",
            data={"hidden": "false"}, timeout=30,
        )
        r.raise_for_status()
        return "enabled"

    def get_course_copy_source(self, canvas_course_id):
        """Return the Canvas course id this course was copied FROM, or None.

        Reads the Content Migrations API and looks for a `course_copy_importer`
        migration; its `settings.source_course_id` is the source course. If a
        course was copied more than once, prefer a completed migration and the
        most recent one. Returns the source id as a string, or None if the
        course wasn't created by a course copy (or the lookup isn't permitted).
        """
        try:
            r = self._get(
                f"/api/v1/courses/{canvas_course_id}/content_migrations",
                params={"per_page": 50})
        except requests.HTTPError:
            return None                       # 403/404 etc. -> treat as no source
        best = None                            # (completed_flag, created_at, source)
        for m in r.json() or []:
            if m.get("migration_type") != "course_copy_importer":
                continue
            src = (m.get("settings") or {}).get("source_course_id")
            if not src:
                continue
            key = (m.get("workflow_state") == "completed",
                   m.get("created_at") or "")
            if best is None or key > best[0]:
                best = (key, str(src))
        return best[1] if best else None

    def get_course_teacher_logins(self, course_id):
        """Return the teacher login_ids for a course (lowercased), or [] if the
        course has none or the lookup isn't permitted. Used to confirm a
        course-copy source is taught by the destination course's instructor."""
        try:
            r = self._get(f"/api/v1/courses/{course_id}/users",
                          params={"enrollment_type[]": "teacher", "per_page": 100})
        except requests.HTTPError:
            return []
        out = []
        for u in r.json() or []:
            login = (u.get("login_id") or "").strip().lower()
            if login:
                out.append(login)
        return out
