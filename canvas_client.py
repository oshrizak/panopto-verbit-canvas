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
        for attempt in range(5):
            r = self.s.get(f"{self.base}{path}", timeout=30, **kw)
            if r.status_code == 403 and "throttle" in r.text.lower():
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r
        r.raise_for_status()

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
