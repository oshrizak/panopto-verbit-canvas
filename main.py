"""CLI entry point.

    python main.py --dry-run            # default: report what WOULD change, no writes
    python main.py --apply              # make changes (Canvas nav + Verbit captions)
    python main.py --apply --limit 25   # cap rows while validating

Under --apply the pipeline writes two things:
  * enables the Panopto course-nav tab in Canvas where it's hidden
  * sets the configured caption provider (VERBIT_PROVIDER_ID) on course + My Recordings
    folders that are empty or on a REPLACEABLE_PROVIDER_IDS provider
    (folders on human/AST/Zoom providers are left untouched)
"""
import argparse
import json

import pipeline
from logsetup import setup_logging


def main():
    ap = argparse.ArgumentParser(description="Panopto + Verbit enablement pipeline")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--dry-run", action="store_true",
                   help="Report what WOULD change; make no writes (default).")
    g.add_argument("--apply", action="store_true",
                   help="Apply changes: enable Panopto nav tab + set Verbit captions.")
    ap.add_argument("--limit", type=int, default=None,
                    help="Process at most N courses (for testing).")
    ap.add_argument("--count-sessions", action="store_true",
                    help="Also count existing videos per folder (backfill sizing; "
                         "slower — adds one API call per provisioned folder).")
    ap.add_argument("--recheck-tabs", action="store_true",
                    help="Ignore the tab cache and re-check every course's Canvas tab.")
    ap.add_argument("--skip-course-copy", action="store_true",
                    help="Skip course-copy reconciliation (populating empty folders "
                         "from a Canvas course-copy source). On by default.")
    ap.add_argument("--history", action="store_true",
                    help="One-time historical backfill: run course-copy reconciliation "
                         "over PAST-term courses only (no tab/caption changes).")
    ap.add_argument("--verbose", action="store_true",
                    help="Verbose (DEBUG) console logging.")
    args = ap.parse_args()

    _, logfile = setup_logging(pipeline.OUT, verbose=args.verbose)

    dry_run = not args.apply       # dry-run unless --apply is explicit

    # One-time historical backfill: reconcile course-copy videos into empty
    # folders for PAST-term courses only (no tab/caption changes).
    if args.history:
        summary = pipeline.run_reconcile(dry_run=dry_run, limit=args.limit,
                                         term_scope="past")
        print(json.dumps(summary, indent=2))
        print(f"\nMode: {'DRY-RUN (no writes)' if dry_run else 'APPLY (writes ON)'}"
              f"  (historical backfill)")
        print(f"Log:     {logfile}")
        print(f"History: {summary['coursecopy_history_csv']}  "
              f"({summary['folders_checked']} folders checked, "
              f"{summary['videos_copied']} videos copied)")
        return

    course_copy = False if args.skip_course_copy else None   # None -> config default
    summary = pipeline.run(dry_run=dry_run, limit=args.limit,
                           count_sessions=args.count_sessions,
                           recheck_tabs=args.recheck_tabs,
                           course_copy=course_copy)
    print(json.dumps(summary, indent=2))
    print(f"\nMode: {'DRY-RUN (no writes)' if dry_run else 'APPLY (writes ON)'}")
    print(f"Log:      {logfile}")
    print(f"Audit:    {summary['audit_csv']}")
    print(f"Captions: {summary['caption_csv']}  ({summary['folders_considered']} folders considered)")
    if summary.get("coursecopy_csv"):
        print(f"CourseCopy: {summary['coursecopy_csv']}  "
              f"({summary['coursecopy_folders']} courses checked, "
              f"{summary['coursecopy_videos_copied']} videos copied)")
    if summary.get("backfill_csv"):
        print(f"Backfill: {summary['backfill_csv']}  "
              f"({summary['backfill_folders']} folders, {summary['backfill_videos']} existing videos to order)")


if __name__ == "__main__":
    main()
