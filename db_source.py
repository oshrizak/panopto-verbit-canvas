"""Pull the current-term course + teacher list straight from MariaDB.

This is the same self-advancing query we built earlier: every course whose
term end_date is today or later, deleted courses excluded.  Teachers are
GROUP_CONCAT'd so multiple instructors come back as one comma-joined string.
"""
from dataclasses import dataclass, field
from typing import List
import pymysql

import config

COURSE_QUERY = """
SET SESSION group_concat_max_len = 100000;
"""

SELECT_QUERY = """
SELECT
    c.canvas_course_id,
    c.course_id            AS sis_course_id,
    c.long_name,
    c.term_id,
    tm.name                AS term_name,
    c.status               AS course_status,
    s_agg.all_section_ids,
    t_agg.teachers,
    t_agg.teacher_emails,
    t_agg.teacher_logins
FROM prov_courses c
JOIN prov_terms tm ON c.term_id = tm.term_id
LEFT JOIN (
    SELECT canvas_course_id,
           GROUP_CONCAT(DISTINCT section_id SEPARATOR ', ') AS all_section_ids
    FROM prov_sections
    GROUP BY canvas_course_id
) s_agg ON c.canvas_course_id = s_agg.canvas_course_id
LEFT JOIN (
    SELECT e.canvas_course_id,
           GROUP_CONCAT(DISTINCT u.full_name ORDER BY u.full_name SEPARATOR ', ') AS teachers,
           GROUP_CONCAT(DISTINCT u.email     ORDER BY u.email     SEPARATOR ', ') AS teacher_emails,
           GROUP_CONCAT(DISTINCT u.login_id  ORDER BY u.login_id  SEPARATOR ', ') AS teacher_logins
    FROM prov_enrollments e
    JOIN prov_users u ON e.canvas_user_id = u.canvas_user_id
    WHERE e.role = 'teacher'
    GROUP BY e.canvas_course_id
) t_agg ON c.canvas_course_id = t_agg.canvas_course_id
WHERE CAST(tm.end_date AS DATE) >= CURDATE()
  AND c.status <> 'deleted'
ORDER BY tm.end_date, c.course_id
"""


@dataclass
class Course:
    canvas_course_id: str
    sis_course_id: str
    long_name: str
    term_id: str
    term_name: str
    course_status: str
    section_ids: str
    teachers: List[str] = field(default_factory=list)
    teacher_emails: List[str] = field(default_factory=list)
    teacher_logins: List[str] = field(default_factory=list)


def _split(val) -> List[str]:
    if not val:
        return []
    return [p.strip() for p in str(val).split(",") if p.strip()]


def fetch_courses(limit=None) -> List[Course]:
    conn = pymysql.connect(
        host=config.DB_HOST, port=config.DB_PORT,
        user=config.DB_USER, password=config.DB_PASSWORD,
        database=config.DB_NAME, cursorclass=pymysql.cursors.DictCursor,
    )
    courses: List[Course] = []
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION group_concat_max_len = 100000")
            sql = SELECT_QUERY
            if limit:
                sql += f"\nLIMIT {int(limit)}"
            cur.execute(sql)
            for r in cur.fetchall():
                courses.append(Course(
                    canvas_course_id=str(r["canvas_course_id"]),
                    sis_course_id=str(r.get("sis_course_id") or ""),
                    long_name=r.get("long_name") or "",
                    term_id=str(r.get("term_id") or ""),
                    term_name=r.get("term_name") or "",
                    course_status=r.get("course_status") or "",
                    section_ids=r.get("all_section_ids") or "",
                    teachers=_split(r.get("teachers")),
                    teacher_emails=_split(r.get("teacher_emails")),
                    teacher_logins=_split(r.get("teacher_logins")),
                ))
    finally:
        conn.close()
    return courses
