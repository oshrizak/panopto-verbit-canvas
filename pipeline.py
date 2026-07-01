"""Orchestration. For every current-term course:

  1. Enable the Panopto course-nav tool in Canvas where it's hidden.
  2. Look up the provisioned Panopto course folder (by Canvas external context).
  3. Set Verbit Unlimited as the folder's caption provider (policy below).
  4. Do the same for each instructor's 'My Recordings' folder (Zoom lands here).

Caption policy (accessibility-aware): a folder is changed ONLY if it has no
provider yet or is on basic 'Automatic Machine Captions'
(config.REPLACEABLE_PROVIDER_IDS). Folders deliberately on human-caption /
AST CaptionSync / Zoom-import providers are LEFT UNTOUCHED.

WRITES (Canvas nav tab + caption provider) happen only when dry_run=False
(i.e. `--apply`). In dry-run, actions are reported as 'would_*'.

Outputs:
  audit_report.csv    - one row per course (tab state/action, folder, caption).
  caption_actions.csv  - one row per folder considered (course + My Recordings):
                         previous provider, decision, new provider.
"""
import csv
import datetime as dt
import logging
from collections import Counter
from pathlib import Path

import config
import db_source
import state
from canvas_client import CanvasClient
from panopto_client import PanoptoClient

OUT = Path(__file__).parent / "output"
log = logging.getLogger("pipeline")


def run(dry_run=True, limit=None, out_dir=OUT, count_sessions=False,
        recheck_tabs=False):
    out_dir.mkdir(exist_ok=True)
    log.info("run start | mode=%s limit=%s count_sessions=%s recheck_tabs=%s",
             "DRY-RUN" if dry_run else "APPLY", limit, count_sessions, recheck_tabs)

    courses = db_source.fetch_courses(limit=limit or config.COURSE_LIMIT)
    log.info("loaded %d courses from DB", len(courses))
    canvas = CanvasClient()
    pan = PanoptoClient()

    audit_rows = []
    caption_rows = []        # per-folder caption decisions/actions
    seen_personal = set()    # process each teacher's My Recordings once
    tally = Counter()

    # Tab cache: skip Canvas calls for courses already known-enabled.
    tab_cache = set() if recheck_tabs else state.load_tab_cache(out_dir)
    log.info("tab cache loaded: %d courses known-enabled%s",
             len(tab_cache), " (ignored: --recheck-tabs)" if recheck_tabs else "")

    # Batch-lookup all provisioned course folders once (≈6 calls total), then
    # each course is a free dict lookup instead of a per-course SOAP call.
    course_index = pan.build_course_folder_index([c.canvas_course_id for c in courses])
    log.info("course-folder index built: %d provisioned folders", len(course_index))

    # Personal "My Recordings" folders: enumerate once, then match each teacher
    # by their login_id (folder named "<prefix><login_id>").
    personal_index = pan.build_personal_folder_index()
    log.info("personal-folder index built: %d folders", len(personal_index))

    total = len(courses)
    for n, c in enumerate(courses, 1):
        if n % 250 == 0:
            log.info("progress: %d/%d courses", n, total)
        row = {
            "canvas_course_id": c.canvas_course_id,
            "sis_course_id": c.sis_course_id,
            "long_name": c.long_name,
            "term_id": c.term_id,
            "term_name": c.term_name,
            "teachers": "; ".join(c.teachers),
            "section_ids": c.section_ids,
            "canvas_tab_state": "",
            "canvas_action": "",
            "panopto_folder_found": "",
            "panopto_folder_id": "",
            "course_caption_before": "",
            "course_caption_action": "",
            "error": "",
        }

        # 1) Canvas nav tool (skip if the tab is already known-enabled) --------
        if c.canvas_course_id in tab_cache:
            row["canvas_tab_state"] = "cached"
            row["canvas_action"] = "cached_enabled"
            tally["canvas:cached_enabled"] += 1
        else:
            try:
                tab = canvas.find_panopto_tab(c.canvas_course_id)
                row["canvas_tab_state"] = (
                    "absent" if tab is None
                    else ("hidden" if tab.get("hidden") else "visible"))
                action = canvas.enable_panopto_tab(
                    c.canvas_course_id, tab, dry_run=dry_run)
                row["canvas_action"] = action
                tally[f"canvas:{action}"] += 1
                if action in ("already_enabled", "enabled"):
                    tab_cache.add(c.canvas_course_id)
            except Exception as e:  # noqa: BLE001 - keep the run going
                log.warning("canvas tab %s: %s", c.canvas_course_id, e)
                row["error"] += f"canvas:{e}; "

        # 2) Panopto course folder + caption (from the prebuilt index) ---------
        try:
            folder = course_index.get(c.canvas_course_id)
            if folder:
                fid = _folder_id(folder)
                row["panopto_folder_found"] = "yes"
                row["panopto_folder_id"] = fid
                action, before, after = _caption_decide_apply(pan, fid, dry_run)
                row["course_caption_before"] = before
                row["course_caption_action"] = action
                tally[f"caption:{action}"] += 1
                sessions = pan.get_folder_session_count(fid) if count_sessions else ""
                caption_rows.append(_caption_row(
                    "course", fid, _folder_name(folder),
                    c.canvas_course_id, before, action, after, sessions))
            else:
                row["panopto_folder_found"] = "no"   # not provisioned yet
                tally["folder:not_provisioned"] += 1
        except Exception as e:  # noqa: BLE001
            log.warning("course folder %s: %s", c.canvas_course_id, e)
            row["error"] += f"panopto_folder:{e}; "

        # 3) Instructor My Recordings folders (matched by login_id) ------------
        for login in c.teacher_logins:
            if not login or login in seen_personal:
                continue
            seen_personal.add(login)
            fid = pan.personal_folder_for_login(personal_index, login)
            if not fid:
                tally["personal:no_folder_yet"] += 1
                continue
            try:
                action, before, after = _caption_decide_apply(pan, fid, dry_run)
                tally[f"caption:{action}"] += 1
                sessions = pan.get_folder_session_count(fid) if count_sessions else ""
                caption_rows.append(_caption_row(
                    "my_recordings", fid,
                    config.PANOPTO_PERSONAL_FOLDER_PREFIX + login,
                    login, before, action, after, sessions))
            except Exception as e:  # noqa: BLE001
                log.warning("personal folder %s: %s", login, e)
                row["error"] += f"personal:{login}:{e}; "

        audit_rows.append(row)

    _write_csv(out_dir / "audit_report.csv", audit_rows)
    _write_csv(out_dir / "caption_actions.csv", caption_rows)

    # Persist the tab cache (apply-mode only, so dry runs stay side-effect free).
    if not dry_run:
        state.save_tab_cache(out_dir, tab_cache)
        log.info("tab cache saved: %d courses known-enabled", len(tab_cache))

    # Backfill worklist: provisioned folders that hold existing videos, sorted
    # by video count. Hand this to Panopto to bulk-order Verbit for existing
    # content (the API can't order from a provider; ordering is admin-side).
    backfill = []
    backfill_videos = 0
    if count_sessions:
        backfill = [r for r in caption_rows if _vcount(r.get("existing_videos")) > 0]
        backfill.sort(key=lambda r: _vcount(r.get("existing_videos")), reverse=True)
        backfill_videos = sum(_vcount(r.get("existing_videos")) for r in backfill)
        _write_csv(out_dir / "backfill_worklist.csv", backfill)

    summary = dict(sorted(tally.items()))
    log.info("run complete | %s", summary)
    return {
        "courses": len(courses),
        "audit_csv": str(out_dir / "audit_report.csv"),
        "caption_csv": str(out_dir / "caption_actions.csv"),
        "backfill_csv": str(out_dir / "backfill_worklist.csv") if count_sessions else None,
        "folders_considered": len(caption_rows),
        "backfill_folders": len(backfill),
        "backfill_videos": backfill_videos,
        "summary": summary,
        "dry_run": dry_run,
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
    }


def _vcount(v):
    """Normalize an existing_videos cell ('', int, or '250+') to an int."""
    if isinstance(v, int):
        return v
    if isinstance(v, str) and v.rstrip("+").isdigit():
        return int(v.rstrip("+"))
    return 0


def _caption_decide_apply(pan, folder_id, dry_run):
    """Returns (action, before_provider, after_provider).
    action in: already_verbit | left_untouched | would_set_verbit | set_verbit | error
    """
    if not folder_id:
        return ("error", "unknown", "")
    pid, pname = pan.get_folder_caption_provider(folder_id)
    if pname == "__error__":
        return ("error", "unknown", "")
    if pid == config.VERBIT_PROVIDER_ID:
        return ("already_verbit", pname, "")
    replaceable = (pid is None) or (pid in config.REPLACEABLE_PROVIDER_IDS)
    if not replaceable:
        return ("left_untouched", pname or "(none)", "")   # accommodation/other
    before = pname or "(none)"
    if dry_run:
        return ("would_set_verbit", before, "")
    new = pan.set_folder_caption_provider(folder_id, config.VERBIT_PROVIDER_ID)
    return ("set_verbit", before, new or config.VERBIT_PROVIDER_NAME)


def _caption_row(ftype, fid, fname, owner, before, action, after, sessions=""):
    return {
        "folder_type": ftype,
        "folder_id": fid,
        "folder_name": fname,
        "course_or_owner": owner,
        "provider_before": before,
        "action": action,
        "provider_after": after,
        "existing_videos": sessions,
    }


# ---- helpers tolerating REST dicts and zeep objects ----
def _attr(obj, *names):
    for n in names:
        if isinstance(obj, dict) and n in obj:
            return obj[n]
        if hasattr(obj, n):
            return getattr(obj, n)
    return None


def _folder_id(folder):
    return str(_attr(folder, "Id", "id", "PublicID", "FolderId") or "")


def _folder_name(folder):
    return str(_attr(folder, "Name", "name") or "")


def _write_csv(path, rows):
    if not rows:
        path.write_text("")
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
