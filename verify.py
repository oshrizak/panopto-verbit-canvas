"""Read-only verification of the Verbit rollout.

For every current-term course, reports whether it has a Panopto course folder,
and if so whether that folder's caption provider is Verbit. Writes
output/verification.csv and prints a summary. Makes NO changes.

    python verify.py

Statuses per course:
  verbit          - folder exists and is on Verbit Unlimited (the goal)
  no_provider     - folder exists but has no caption provider set
  other_provider  - folder exists on a different provider (see caption_provider)
  no_folder       - course has no Panopto folder yet (can't be captioned)
  read_error      - couldn't read the folder's settings
"""
import csv
import logging
from pathlib import Path

import config
import db_source
import pipeline
from panopto_client import PanoptoClient
from logsetup import setup_logging

log = logging.getLogger("pipeline")


def _fid(folder):
    return (getattr(folder, "Id", None)
            or (folder.get("Id") if isinstance(folder, dict) else None))


def run(out_dir=pipeline.OUT):
    out_dir = Path(out_dir)
    out_dir.mkdir(exist_ok=True)
    pan = PanoptoClient()
    courses = db_source.fetch_courses()
    log.info("verify: %d current-term courses", len(courses))
    idx = pan.build_course_folder_index([c.canvas_course_id for c in courses])
    log.info("verify: %d course folders provisioned", len(idx))

    rows = []
    n = dict(verbit=0, no_provider=0, other_provider=0, no_folder=0, read_error=0)
    for i, c in enumerate(courses, 1):
        if i % 250 == 0:
            log.info("verify progress: %d/%d", i, len(courses))
        folder = idx.get(c.canvas_course_id)
        if not folder:
            n["no_folder"] += 1
            rows.append(_row(c, "", "no_folder", ""))
            continue
        fid = _fid(folder)
        pid, pname = pan.get_folder_caption_provider(fid)
        if pname == "__error__":
            status = "read_error"
        elif pid == config.VERBIT_PROVIDER_ID:
            status = "verbit"
        elif pid is None:
            status = "no_provider"
        else:
            status = "other_provider"
        n[status] += 1
        rows.append(_row(c, fid, status, pname or ""))

    out = out_dir / "verification.csv"
    _write(out, rows)
    summary = {
        "courses": len(courses),
        "with_folder": len(idx),
        "no_folder": n["no_folder"],
        "folders_on_verbit": n["verbit"],
        "folders_no_provider": n["no_provider"],
        "folders_other_provider": n["other_provider"],
        "read_errors": n["read_error"],
    }
    log.info("verify complete | %s", summary)
    return summary, str(out)


def _row(c, fid, status, provider):
    return {
        "canvas_course_id": c.canvas_course_id,
        "sis_course_id": c.sis_course_id,
        "long_name": c.long_name,
        "term_name": c.term_name,
        "folder_id": fid,
        "status": status,
        "caption_provider": provider,
    }


def _write(path, rows):
    if not rows:
        Path(path).write_text("")
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main():
    _, logfile = setup_logging(pipeline.OUT)
    summary, out = run()
    print(summary)
    print(f"Report: {out}")
    print(f"Log:    {logfile}")


if __name__ == "__main__":
    main()
