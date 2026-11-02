"""COURSE_SOURCE=db: pull courses + teachers from a MariaDB/MySQL provisioning
database with the prov_* tables (prov_courses, prov_terms, prov_enrollments,
prov_users, prov_sections). Panopto's Canvas provisioning DB has this shape;
if your schema differs, adjust the SQL here and nothing else.

"Current term" is self-advancing: every course whose term end_date is today or
later, deleted courses excluded. Teachers are GROUP_CONCAT'd so multiple
instructors come back as one comma-joined string. Teacher role matching is
LIKE '%teacher%' so custom spellings ("Teacher", "TeacherEnrollment",
"teacher_of_record") all count; `python audit.py skipped` lists the spellings
present in your DB.
"""
from typing import List
import pymysql

import config
from course_source import Course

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
    t_agg.teacher_logins,
    t_agg.teacher_ids
FROM prov_courses c
JOIN prov_terms tm ON c.term_id = tm.term_id
LEFT JOIN (
    SELECT canvas_course_id,
           GROUP_CONCAT(DISTINCT section_id SEPARATOR ', ') AS all_section_ids
    FROM prov_sections
    GROUP BY canvas_course_id
) s_agg ON c.canvas_course_id = s_agg.canvas_course_id
LEFT JOIN (
    -- one row per (course, teacher) first, so the four lists stay aligned
    SELECT t.canvas_course_id,
           GROUP_CONCAT(t.full_name      ORDER BY t.canvas_user_id SEPARATOR '|') AS teachers,
           GROUP_CONCAT(t.email          ORDER BY t.canvas_user_id SEPARATOR '|') AS teacher_emails,
           GROUP_CONCAT(t.login_id       ORDER BY t.canvas_user_id SEPARATOR '|') AS teacher_logins,
           GROUP_CONCAT(t.canvas_user_id ORDER BY t.canvas_user_id SEPARATOR '|') AS teacher_ids
    FROM (
        SELECT DISTINCT e.canvas_course_id, u.canvas_user_id,
               COALESCE(u.full_name, '') AS full_name,
               COALESCE(u.email, '')     AS email,
               COALESCE(u.login_id, '')  AS login_id
        FROM prov_enrollments e
        JOIN prov_users u ON e.canvas_user_id = u.canvas_user_id
        WHERE LOWER(e.role) LIKE '%teacher%'
    ) t
    GROUP BY t.canvas_course_id
) t_agg ON c.canvas_course_id = t_agg.canvas_course_id
WHERE c.status <> 'deleted'
"""

_TERM_CLAUSE = {
    "current": "AND CAST(tm.end_date AS DATE) >= CURDATE()",
    "past": "AND CAST(tm.end_date AS DATE) < CURDATE()",
    "all": "",
}
_ORDER = "ORDER BY tm.end_date, c.course_id"


def connect():
    return pymysql.connect(
        host=config.DB_HOST, port=config.DB_PORT,
        user=config.DB_USER, password=config.DB_PASSWORD,
        database=config.DB_NAME, cursorclass=pymysql.cursors.DictCursor,
    )


def _split(val) -> List[str]:
    if not val:
        return []
    return [p.strip() for p in str(val).split("|")]


def fetch_courses(limit=None, term_scope="current") -> List[Course]:
    conn = connect()
    courses: List[Course] = []
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION group_concat_max_len = 100000")
            sql = f"{SELECT_QUERY}\n  {_TERM_CLAUSE[term_scope]}\n{_ORDER}"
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
                    teacher_ids=_split(r.get("teacher_ids")),
                ))
    finally:
        conn.close()
    return courses
