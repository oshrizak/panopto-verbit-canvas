"""Read-only audits. Makes NO changes.

    python audit.py coverage              # per-course funnel + gaps  -> output/coverage.csv
    python audit.py coverage --captions   # ...also read each folder's caption provider (slow)
    python audit.py providers             # Panopto provider GUIDs + current .env settings
    python audit.py skipped               # courses with a teacher but no Panopto folder

Provider names come from the Panopto API at run time, so nothing here is tied
to one campus. Providers that are neither the target (VERBIT_PROVIDER_ID) nor
in REPLACEABLE_PROVIDER_IDS are shown as PROTECTED: the pipeline never
overwrites them (human captions, accommodation providers, AST, etc.).
"""
import argparse
import csv
from collections import Counter
from pathlib import Path

import config
import course_source
import pipeline
from panopto_client import PanoptoClient

TARGET = config.VERBIT_PROVIDER_ID


def _fid(f):
    return getattr(f, "Id", None) or (f.get("Id") if isinstance(f, dict) else None)


def _provider_names(c):
    """{guid: label} from the site's own provider list, annotated with how the
    pipeline treats each one."""
    names = {None: "(none set)"}
    for p in c.list_caption_providers():
        pid = p.get("Id") if isinstance(p, dict) else getattr(p, "Id", None)
        name = (p.get("DisplayName") or p.get("Name")) if isinstance(p, dict) \
            else getattr(p, "Name", None)
        if pid == TARGET:
            tag = "TARGET"
        elif pid in config.REPLACEABLE_PROVIDER_IDS:
            tag = "replaceable"
        else:
            tag = "PROTECTED"
        names[pid] = f"{name}  [{tag}]"
    return names


def _write(rows, name):
    out = Path(pipeline.OUT)
    out.mkdir(parents=True, exist_ok=True)
    path = out / name
    if rows:
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    return path


def cmd_coverage(args):
    courses = course_source.fetch_courses()
    c = PanoptoClient()
    idx = c.build_course_folder_index([k.canvas_course_id for k in courses])

    out, tally = [], Counter()
    for k in courses:
        cid = k.canvas_course_id
        folder = idx.get(cid)
        teachers = len([t for t in k.teacher_ids if t])
        rec = {"canvas_course_id": cid,
               "sis_course_id": k.sis_course_id,
               "course": k.long_name[:60],
               "term": k.term_name,
               "teachers": teachers,
               "folder_id": _fid(folder) if folder else "",
               "caption_provider": "", "status": ""}
        if not folder:
            rec["status"] = "no_folder:no_teacher" if not teachers else "no_folder"
        else:
            rec["status"] = "ok"
        out.append(rec)

    names = {}
    if args.captions:
        names = _provider_names(c)
        have = [r for r in out if r["folder_id"]]
        print(f"reading caption provider on {len(have)} folders (rate-limited)...")
        for rec in have:
            try:
                pid, _ = c.get_folder_caption_provider(rec["folder_id"])
            except Exception as e:  # noqa: BLE001
                pid = f"ERROR:{e}"
            rec["caption_provider"] = pid or "(none)"
            if pid != TARGET:
                rec["status"] = "wrong_caption_provider"

    for rec in out:
        tally[rec["status"]] += 1
    path = _write(out, "coverage.csv")

    print(f"\n=== COVERAGE (current-term, non-deleted; source: {course_source.describe()}) ===")
    print(f"  courses            : {len(out)}")
    print(f"  Panopto folders    : {len(idx)}")
    for k, v in tally.most_common():
        print(f"    {v:6d}  {k}")
    if args.captions:
        prov = Counter(r["caption_provider"] for r in out if r["folder_id"])
        print("  caption providers  :")
        for pid, n in prov.most_common():
            print(f"    {n:6d}  {names.get(pid, pid)}")
    print(f"\ndetail -> {path}")


def cmd_providers(_args):
    c = PanoptoClient()
    names = _provider_names(c)
    print("=== Panopto caption providers (GUID    Name  [how the pipeline treats it]) ===")
    for pid, label in names.items():
        if pid:
            print(f"  {pid}    {label}")
    print("\n=== current .env selection ===")
    for k in ("VERBIT_PROVIDER_NAME", "VERBIT_PROVIDER_ID", "REPLACEABLE_PROVIDER_IDS",
              "VERBIT_AD_PROVIDER_NAME", "VERBIT_AD_PROVIDER_ID",
              "VERBIT_AD_PROVIDER_INSTANCE_ID", "AD_ENABLED"):
        v = getattr(config, k, "(not set)")
        print(f"  {k} = {','.join(sorted(v)) if isinstance(v, set) else v}")
    if not TARGET:
        print("\n  VERBIT_PROVIDER_ID is blank: copy your caption provider's GUID from "
              "the list above into .env.")
    print("\nFor audio-description providers run:  python ad_sweep.py --list-providers")


def cmd_skipped(_args):
    courses = [k for k in course_source.fetch_courses() if any(k.teacher_ids)]
    c = PanoptoClient()
    idx = c.build_course_folder_index([k.canvas_course_id for k in courses])
    missing = [k for k in courses if k.canvas_course_id not in idx]
    multi = sum(1 for k in missing if len([t for t in k.teacher_ids if t]) > 1)

    print(f"courses with a teacher of record : {len(courses)}")
    print(f"Panopto folders found            : {len(idx)}")
    print(f"STILL MISSING                    : {len(missing)}")
    print(f"  with >1 teacher (retryable)    : {multi}")
    print(f"  single teacher (act-as block)  : {len(missing) - multi}")

    out = [{"canvas_course_id": k.canvas_course_id,
            "course": k.long_name[:60],
            "term": k.term_name,
            "n_teachers": len([t for t in k.teacher_ids if t]),
            "teacher_ids": ",".join(t for t in k.teacher_ids if t),
            "teacher_logins": ",".join(l for l in k.teacher_logins if l)} for k in missing]
    print(f"\ndetail -> {_write(out, 'skipped.csv')}")


def main():
    ap = argparse.ArgumentParser(description="Read-only audits (no changes)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("coverage", help="course -> folder -> caption funnel + gaps")
    p.add_argument("--captions", action="store_true", help="also read caption providers (slow)")
    p.set_defaults(fn=cmd_coverage)
    p = sub.add_parser("providers", help="list Panopto providers + .env selection")
    p.set_defaults(fn=cmd_providers)
    p = sub.add_parser("skipped", help="courses with a teacher but no Panopto folder")
    p.set_defaults(fn=cmd_skipped)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
