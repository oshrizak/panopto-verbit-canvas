"""Where the pipeline gets its list of current-term courses and teachers.

Every script imports from here, never from db_source / canvas_source
directly, so switching a campus between the two is a one-line .env change:

    COURSE_SOURCE=canvas   # Canvas REST API (default; works anywhere)
    COURSE_SOURCE=db       # MariaDB/MySQL provisioning DB with prov_* tables

Both back ends return the same `Course` objects, so nothing downstream knows
or cares which one is in use.
"""
from dataclasses import dataclass, field
from typing import Dict, List

import config


@dataclass
class Course:
    canvas_course_id: str
    sis_course_id: str = ""
    long_name: str = ""
    term_id: str = ""
    term_name: str = ""
    course_status: str = ""
    section_ids: str = ""
    teachers: List[str] = field(default_factory=list)         # display names
    teacher_emails: List[str] = field(default_factory=list)
    teacher_logins: List[str] = field(default_factory=list)   # login_id (SSO id)
    teacher_ids: List[str] = field(default_factory=list)      # Canvas user ids


def _backend():
    src = config.COURSE_SOURCE
    if src == "db":
        import db_source
        return db_source
    if src == "canvas":
        import canvas_source
        return canvas_source
    raise RuntimeError(f"COURSE_SOURCE must be 'canvas' or 'db', not {src!r}")


def fetch_courses(limit=None, term_scope="current") -> List[Course]:
    """All non-deleted courses in scope, with their teachers of record.
    Courses with no teacher ARE included (teachers == []), so audits can
    report them. term_scope: current (end date today or later; the nightly
    default), past, or all."""
    if term_scope not in ("current", "past", "all"):
        raise ValueError("term_scope must be current, past or all")
    return _backend().fetch_courses(limit=limit, term_scope=term_scope)


def fetch_courses_with_teacher(limit=None) -> List[dict]:
    """Rows for scripts that act *as* an instructor (provisioner.py and the
    AD scripts): only courses that have at least one teacher with a Canvas
    user id. Shape: {canvas_course_id, teacher_ids: "id,id", teacher: name}."""
    rows = []
    for c in fetch_courses(limit=limit):
        ids = [t for t in c.teacher_ids if t]
        if not ids:
            continue
        rows.append({
            "canvas_course_id": c.canvas_course_id,
            "teacher_ids": ",".join(ids),
            "teacher": next((n for n in c.teachers if n), ""),
        })
    return rows


def fetch_faculty() -> Dict[str, dict]:
    """{login_id(lower): {"email":..., "name":...}} for every distinct teacher
    of record on a current-term course. Used by zoom_group_sync.py."""
    out: Dict[str, dict] = {}
    for c in fetch_courses():
        for i, login in enumerate(c.teacher_logins):
            key = (login or "").strip().lower()
            if not key:
                continue
            rec = out.setdefault(key, {"email": "", "name": ""})
            if not rec["email"] and i < len(c.teacher_emails):
                rec["email"] = c.teacher_emails[i] or ""
            if not rec["name"] and i < len(c.teachers):
                rec["name"] = c.teachers[i] or ""
    return out


def describe() -> str:
    """One-line description of the active source, for logs and preflight."""
    if config.COURSE_SOURCE == "db":
        return f"db ({config.DB_USER}@{config.DB_HOST}:{config.DB_PORT}/{config.DB_NAME})"
    return f"canvas ({config.CANVAS_BASE_URL}, account {config.CANVAS_ACCOUNT_ID})"
