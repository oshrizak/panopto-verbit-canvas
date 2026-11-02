"""Course-copy reconciliation: a safety net for Panopto's native Course Copy V2.

Panopto's Canvas integration is configured to "Copy videos from original course
upon provisioning" — when a new course folder is provisioned, it reference-copies
the prior course's videos in. That fires at *provision time*, though, using the
Canvas course-copy link. If a folder was pre-provisioned (e.g. by provisioner.py)
BEFORE the instructor did their Canvas course copy, the native copy never runs and
the new folder stays empty.

This module closes that gap. For a destination course whose Panopto folder is
EMPTY, it:

  1. asks the Canvas Content Migrations API which course it was copied FROM,
  2. looks up that source course's Panopto folder (same canvasprod\\<id> lookup),
  3. reference-copies the source's videos into the empty destination folder.

Design guarantees (so it can't clash with the native feature or itself):
  * It only ever writes into folders that are COMPLETELY EMPTY, so it never
    duplicates content the native copy already placed, and repeat runs are safe
    (once populated, a folder is no longer empty and is skipped).
  * Reference copies by default: shared media, captions carry over, no extra
    storage.
  * All WRITES are gated behind apply mode (dry_run=False).

reconcile_course() returns a dict describing what happened, including `done`:
True means "settled — cache it and don't check again"; False means "re-check on
the next run" (e.g. empty but no source copy has happened yet).
"""
import logging

import config

log = logging.getLogger("pipeline")


def _attr(obj, *names):
    for n in names:
        if isinstance(obj, dict) and n in obj:
            return obj[n]
        if hasattr(obj, n):
            return getattr(obj, n)
    return None


def _folder_id(folder):
    return str(_attr(folder, "Id", "id", "PublicID", "FolderId") or "")


def _norm_user(u):
    """Normalize a Canvas login_id or Panopto username to a comparable key by
    dropping any provider prefix ("sso\\jdoe" -> "jdoe") and casing."""
    return (u or "").split("\\")[-1].strip().lower()


def _result(action, done, **extra):
    base = {
        "action": action,
        "done": done,
        "source_course_id": "",
        "source_folder_id": "",
        "sessions_in_source": 0,
        "sessions_copied": 0,
        "errors": 0,
        "source_teachers": "",
        "distinct_creators": "",
        "videos_creator_other": 0,
        "detail": "",
    }
    base.update(extra)
    return base


def reconcile_course(pan, canvas, canvas_course_id, dest_folder_id, dry_run,
                     dest_teacher_logins=None):
    """Populate an empty destination folder from its Canvas course-copy source.

    Returns a result dict (see module docstring). Never raises — per-session
    copy failures are counted and reported, not propagated, so one bad video
    can't abort the nightly run.

    Ownership: when config.COURSE_COPY_REQUIRE_INSTRUCTOR_MATCH is on, the copy
    only proceeds if the destination course's instructor (dest_teacher_logins)
    is also a teacher-of-record on the source course — confirming the videos are
    that instructor's own content. If that can't be confirmed, the copy is
    skipped and flagged for review. Each source video's creator is also recorded
    for audit (best-effort; often a service account, so it doesn't gate).
    """
    # 1) Only touch empty destination folders.
    empty = pan.folder_is_empty(dest_folder_id)
    if empty is None:
        return _result("error_reading_dest", done=False,
                       detail="could not read destination folder sessions")
    if empty is False:
        # Already has content (native copy, prior run, or the instructor's own
        # recordings). Nothing to do, and settled forever.
        return _result("already_has_content", done=True)

    # 2) Which course was this copied from?
    source_id = canvas.get_course_copy_source(canvas_course_id)
    if not source_id:
        # No course-copy source yet. Leave UN-cached so we re-check nightly in
        # case the instructor copies their course later.
        return _result("no_source_yet", done=False)

    # 3) Find the source course's Panopto folder.
    src_folder = pan.get_course_folder_by_external_id(source_id)
    if isinstance(src_folder, dict) and src_folder.get("_error"):
        return _result("source_lookup_error", done=False,
                       source_course_id=source_id,
                       detail=str(src_folder.get("_error")))
    if not src_folder:
        # Source course has no Panopto folder — nothing will ever be there.
        return _result("source_folder_missing", done=True,
                       source_course_id=source_id)
    src_fid = _folder_id(src_folder)

    # 4) Enumerate the source's videos.
    sessions = pan.list_folder_sessions(src_fid, cap=config.COURSE_COPY_MAX_SESSIONS)
    if not sessions:
        return _result("source_empty", done=True,
                       source_course_id=source_id, source_folder_id=src_fid)

    # 5) Instructor-of-record gate. Only copy when the destination course's
    #    instructor is also a teacher on the SOURCE course (their own content).
    #    If it can't be confirmed, skip and flag for review — done=False so a
    #    later enrollment correction lets it proceed on a future run.
    dest_set = {_norm_user(t) for t in (dest_teacher_logins or []) if t and t.strip()}
    src_teachers_str = ""
    if config.COURSE_COPY_REQUIRE_INSTRUCTOR_MATCH:
        src_set = {_norm_user(t) for t in canvas.get_course_teacher_logins(source_id) if t}
        src_teachers_str = ";".join(sorted(src_set))
        if not dest_set:
            return _result("instructor_unverified", done=False,
                           source_course_id=source_id, source_folder_id=src_fid,
                           sessions_in_source=len(sessions), source_teachers=src_teachers_str,
                           detail="no destination teacher on record to verify against")
        if not src_set:
            return _result("instructor_unverified", done=False,
                           source_course_id=source_id, source_folder_id=src_fid,
                           sessions_in_source=len(sessions),
                           detail="could not read source-course teachers")
        if dest_set.isdisjoint(src_set):
            return _result("instructor_mismatch", done=False,
                           source_course_id=source_id, source_folder_id=src_fid,
                           sessions_in_source=len(sessions), source_teachers=src_teachers_str,
                           detail="destination instructor is not a teacher on the source course")

    # 6) Best-effort creator audit. Does NOT gate the copy — the instructor
    #    match above already establishes authorization, and creators are often
    #    service/automation accounts even for the instructor's own recordings.
    creators = {}
    videos_creator_other = 0
    for s in sessions:
        cr = pan.get_session_creator(s.get("Id")) if s.get("Id") else None
        creators[cr or "(unknown)"] = creators.get(cr or "(unknown)", 0) + 1
        ncr = _norm_user(cr)
        if ncr and ncr not in dest_set:
            videos_creator_other += 1
    creators_str = ";".join(f"{k}({v})" for k, v in sorted(creators.items()))

    if dry_run:
        return _result("would_copy", done=False,
                       source_course_id=source_id, source_folder_id=src_fid,
                       sessions_in_source=len(sessions), source_teachers=src_teachers_str,
                       distinct_creators=creators_str, videos_creator_other=videos_creator_other,
                       detail=f"would reference-copy {len(sessions)} video(s)")

    # 7) Copy each session (reference). Count failures rather than aborting.
    copied = 0
    errors = 0
    for s in sessions:
        sid = s.get("Id")
        if not sid:
            continue
        try:
            pan.copy_session(sid, dest_folder_id, s.get("Name") or "Copied video",
                             copy_type=config.COURSE_COPY_TYPE)
            copied += 1
        except Exception as e:  # noqa: BLE001 - record and keep going
            errors += 1
            log.warning("course-copy: session %s -> folder %s failed: %s",
                        sid, dest_folder_id, e)

    action = "copied" if errors == 0 else "copied_with_errors"
    return _result(action, done=True,
                   source_course_id=source_id, source_folder_id=src_fid,
                   sessions_in_source=len(sessions), source_teachers=src_teachers_str,
                   distinct_creators=creators_str, videos_creator_other=videos_creator_other,
                   sessions_copied=copied, errors=errors)
