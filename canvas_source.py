"""COURSE_SOURCE=canvas: pull current-term courses + teachers straight from
the Canvas REST API. No database needed; any campus with a Canvas admin
token can run the pipeline.

How "current term" is decided (mirrors the DB source):
  * every enrollment term under CANVAS_ACCOUNT_ID whose end date is today or
    later is in scope ("current"); "past" = ended before today; "all" = all.
  * terms with NO end date (Canvas's "Default Term", open-ended sandbox
    terms) are skipped unless listed in CANVAS_TERM_IDS, because they hold
    sandboxes and never advance. A notice is logged so nothing disappears
    silently. CANVAS_TERM_IDS, when set, is the whole scope.

Courses come from GET /accounts/{id}/courses?include[]=teachers&include[]=term,
which returns every non-deleted course and its teachers' Canvas ids and
names in one paged call. Login ids and emails (needed for "My Recordings"
folders and the Zoom group) are resolved once per distinct teacher through
GET /users/{id}/profile and cached in output/state/canvas_users.json, so the
first run costs one call per teacher and later runs are nearly free.
"""
import datetime as dt
import json
import logging
from pathlib import Path
from typing import Dict, List

import config
from canvas_client import CanvasClient
from course_source import Course

log = logging.getLogger("pipeline")

_STATE = Path(__file__).parent / "output" / "state" / "canvas_users.json"


def _today():
    return dt.date.today()


def _end_date(term):
    v = term.get("end_at")
    if not v:
        return None
    return dt.datetime.fromisoformat(v.replace("Z", "+00:00")).date()


def terms_in_scope(canvas: CanvasClient, term_scope="current") -> Dict[str, dict]:
    """{term_id(str): term} for the terms the scope selects."""
    acct = config.CANVAS_ACCOUNT_ID
    terms = {}
    # Terms belong to the ROOT account even when courses are scoped to a
    # sub-account, so always read them from "self" (the token's root).
    for t in canvas.get_paged("/api/v1/accounts/self/terms",
                              params={"workflow_state[]": "active"},
                              unwrap="enrollment_terms"):
        terms[str(t["id"])] = t

    if config.CANVAS_TERM_IDS:
        chosen = {k: v for k, v in terms.items() if k in config.CANVAS_TERM_IDS}
        missing = config.CANVAS_TERM_IDS - set(chosen)
        if missing:
            log.warning("canvas_source: CANVAS_TERM_IDS not found in account %s: %s",
                        acct, ", ".join(sorted(missing)))
        return chosen

    today = _today()
    chosen, open_ended = {}, []
    for k, t in terms.items():
        end = _end_date(t)
        if end is None:
            open_ended.append(t.get("name") or k)
            if term_scope == "all":
                chosen[k] = t
            continue
        if term_scope == "all" or (term_scope == "current" and end >= today) \
                or (term_scope == "past" and end < today):
            chosen[k] = t
    if open_ended and term_scope != "all":
        log.info("canvas_source: skipping %d open-ended term(s) with no end date "
                 "(%s); list them in CANVAS_TERM_IDS to include them",
                 len(open_ended), ", ".join(open_ended[:5]))
    return chosen


class _UserCache:
    """login_id / email per Canvas user id, persisted across runs."""

    def __init__(self, path=_STATE):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except Exception:  # noqa: BLE001 - corrupt cache = start fresh
            self.data = {}
        self.dirty = False

    def get(self, canvas: CanvasClient, uid: str) -> dict:
        rec = self.data.get(uid)
        if rec:
            return rec
        try:
            p = canvas.get_json(f"/api/v1/users/{uid}/profile")
            rec = {"login_id": (p.get("login_id") or "").strip(),
                   "email": (p.get("primary_email") or "").strip(),
                   "name": p.get("name") or ""}
        except Exception as e:  # noqa: BLE001 - keep the run going
            log.warning("canvas_source: profile %s: %s", uid, e)
            rec = {"login_id": "", "email": "", "name": "", "error": str(e)[:120]}
            return rec                        # don't cache failures
        self.data[uid] = rec
        self.dirty = True
        return rec

    def save(self):
        if not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=1, sort_keys=True),
                             encoding="utf-8")
        self.dirty = False


def fetch_courses(limit=None, term_scope="current") -> List[Course]:
    canvas = CanvasClient()
    terms = terms_in_scope(canvas, term_scope)
    log.info("canvas_source: %d term(s) in scope (%s): %s", len(terms), term_scope,
             ", ".join(t.get("name") or k for k, t in terms.items()) or "-")
    acct = config.CANVAS_ACCOUNT_ID
    users = _UserCache()

    courses: List[Course] = []
    for tid, term in terms.items():
        params = {"enrollment_term_id": tid, "include[]": ["teachers", "term"],
                  "with_enrollments": "true"}
        for c in canvas.get_paged(f"/api/v1/accounts/{acct}/courses", params=params):
            if c.get("workflow_state") == "deleted":
                continue
            teachers = c.get("teachers") or []
            ids, names, logins, emails = [], [], [], []
            for t in teachers:
                uid = str(t.get("id") or "")
                if not uid:
                    continue
                prof = users.get(canvas, uid)
                ids.append(uid)
                names.append(t.get("display_name") or prof.get("name") or "")
                logins.append(prof.get("login_id") or "")
                emails.append(prof.get("email") or "")
            courses.append(Course(
                canvas_course_id=str(c["id"]),
                sis_course_id=str(c.get("sis_course_id") or ""),
                long_name=c.get("name") or "",
                term_id=tid,
                term_name=term.get("name") or "",
                course_status=c.get("workflow_state") or "",
                section_ids="",
                teachers=names, teacher_emails=emails,
                teacher_logins=logins, teacher_ids=ids,
            ))
            if limit and len(courses) >= int(limit):
                break
        if limit and len(courses) >= int(limit):
            break
    users.save()
    courses.sort(key=lambda c: (c.term_name, int(c.canvas_course_id)))
    return courses
