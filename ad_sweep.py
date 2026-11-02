"""Nightly Audio-Description sweep.

Requests "AI Extended" Audio Description on every current-term course-folder
session that does not already have it, via Panopto's bulk accessibility API
(unlimited on the Verbit contract). Idempotent: sessions that already have AD or
a pending request are reported as excluded and skipped.

Attempt ledger (added 2026-09-14). Panopto reports a session as "Eligible"
again the moment a provider request ERRORS (Verbit rejects audio-only Zoom
imports and other video-less sessions with "no video source"), so without any
memory this sweep re-ordered the same ~19 failing sessions every night and
Verbit saw a fresh round of failed AI-AD jobs each morning. The sweep now keeps
a ledger of what it has ordered (output/state/ad_sweep_attempts.json) and:

  * never orders a session more than AD_SWEEP_MAX_ATTEMPTS times (default 2),
  * never re-orders sooner than AD_SWEEP_RETRY_DAYS after the last attempt
    (default 7), so a transient provider failure still gets one retry,
  * never orders sessions shorter than AD_SWEEP_MIN_SECONDS (default 60):
    mic checks and test clips.

Explicit --sessions runs bypass those holds (still recorded in the ledger).
Sessions that later show AlreadyHasAudioDescription are dropped from the
ledger automatically. Held sessions are listed in the nightly log so a video
that never gets AD is visible instead of silently retried.

    python ad_sweep.py                    # DRY-RUN fleet-wide: enumerate + preview
    python ad_sweep.py --apply            # schedule AD on all eligible sessions
    python ad_sweep.py --course 50594     # limit to one course (test)
    python ad_sweep.py --course 50594 --apply
    python ad_sweep.py --limit-folders 50 # cap folders scanned (test)
    python ad_sweep.py --sessions <guid>,<guid> --apply   # on-demand; bypasses holds
    python ad_sweep.py --seed-exhausted   # one-time: mark every currently-eligible
                                          # session as exhausted (chronic failures)
    python ad_sweep.py --forget <guid>,.. # drop sessions from the ledger (retry them)
    python ad_sweep.py --show-ledger      # print the ledger and exit

Runs nightly from run_pipeline.ps1 after the caption pipeline.
"""
import argparse
import logging
from datetime import datetime, timedelta

import config
import pipeline
from logsetup import setup_logging
from panopto_client import PanoptoClient
from course_source import fetch_courses_with_teacher
from state import load_ad_attempts, save_ad_attempts

log = logging.getLogger("pipeline")   # share the pipeline logger + its file handler

TYPE = "AudioDescription"
# Fallback when VERBIT_AD_PROVIDER_INSTANCE_ID is unset: match the AD provider
# by its display name from the bulk preview response.
AD_NAME_MATCH = (config.VERBIT_AD_PROVIDER_NAME or "").lower()

MAX_ATTEMPTS = int(getattr(config, "AD_SWEEP_MAX_ATTEMPTS", 2))
RETRY_DAYS = int(getattr(config, "AD_SWEEP_RETRY_DAYS", 7))
MIN_SECONDS = int(getattr(config, "AD_SWEEP_MIN_SECONDS", 60))


def _id(x):
    return getattr(x, "Id", None) or (x.get("Id") if isinstance(x, dict) else None)


def chunks(lst, n=100):
    for i in range(0, len(lst), n):
        yield lst[i:i + n]


def _post(c, path, payload):
    r = c._rest("POST", f"https://{c.server}/Panopto/api/v1{path}", json=payload)
    if r.status_code != 200:
        raise RuntimeError(f"{r.status_code} {r.text[:200]}")
    return r.json()


def _now():
    return datetime.now().replace(microsecond=0)


def gather_sessions(c, only_course=None, limit_folders=None, session_ids=None):
    if session_ids:
        return [s.strip() for s in session_ids.split(",") if s.strip()]
    if only_course:
        f = c.get_course_folder_by_external_id(only_course)
        if not f:
            return []
        return [_id(s) for s in c.list_folder_sessions(_id(f))]
    rows = fetch_courses_with_teacher()
    idx = c.build_course_folder_index([r["canvas_course_id"] for r in rows])
    folders = list(idx.values())
    if limit_folders:
        folders = folders[:limit_folders]
    sids = []
    for i, folder in enumerate(folders, 1):
        try:
            sids += [_id(s) for s in c.list_folder_sessions(_id(folder))]
        except Exception as e:  # noqa: BLE001 - one folder never stops the sweep
            log.warning("ad_sweep: list sessions failed for a folder: %s", e)
        if i % 200 == 0:
            log.info("ad_sweep: enumerated %d/%d folders, %d sessions so far",
                     i, len(folders), len(sids))
    return [s for s in sids if s]


# ---------------- attempt ledger ----------------
def _hold_reason(sid, dur, ledger, now):
    """Why the sweep should NOT order AD for this session right now, or None."""
    if dur is not None and dur < MIN_SECONDS:
        return "too_short"
    e = ledger.get(sid)
    if not e:
        return None
    if int(e.get("attempts", 0)) >= MAX_ATTEMPTS:
        return "max_attempts"
    try:
        last = datetime.fromisoformat(e.get("last", ""))
    except (TypeError, ValueError):
        return None
    if now - last < timedelta(days=RETRY_DAYS):
        return "cooldown"
    return None


def _record(ledger, sid, name, now, exhausted=False, note=None):
    e = ledger.setdefault(sid, {"attempts": 0, "first": now.isoformat()})
    e["attempts"] = MAX_ATTEMPTS if exhausted else int(e.get("attempts", 0)) + 1
    e["last"] = now.isoformat()
    if name:
        e["name"] = name
    if note:
        e["note"] = note


def _log_held(held, ledger):
    for reason, items in sorted(held.items()):
        for sid, name, dur in items:
            e = ledger.get(sid, {})
            log.info("ad_sweep: HELD %-12s %s  %r  %ds  attempts=%s  last=%s",
                     reason, sid, name, int(dur or 0),
                     e.get("attempts", 0), (e.get("last") or "-")[:10])


def _summary(eligible, held, excl, sched=0, skip=0):
    return {"eligible": len(eligible), "scheduled": sched, "skipped": skip,
            "held": {k: len(v) for k, v in held.items()}, "excluded": excl}


def run(apply=False, only_course=None, limit_folders=None, provider=None,
        session_ids=None, seed_exhausted=False, ignore_ledger=False):
    c = PanoptoClient()
    c._get_token()

    sids = list(dict.fromkeys(gather_sessions(c, only_course, limit_folders,
                                              session_ids)))
    log.info("ad_sweep: %d unique sessions to evaluate", len(sids))
    if not sids:
        return _summary([], {}, {})

    if provider is None:
        provider = getattr(config, "VERBIT_AD_PROVIDER_INSTANCE_ID", None)

    now = _now()
    ledger = load_ad_attempts(pipeline.OUT)
    bypass = bool(session_ids) or ignore_ledger   # on-demand runs go through
    log.info("ad_sweep: ledger has %d entries (max_attempts=%d retry_days=%d "
             "min_seconds=%d bypass=%s)", len(ledger), MAX_ATTEMPTS, RETRY_DAYS,
             MIN_SECONDS, bypass)

    eligible, held, excl, done, total_dur = [], {}, {}, [], 0.0
    for batch in chunks(sids):
        pv = _post(c, "/accessibility/bulk/preview", {"Type": TYPE, "SessionIds": batch})
        if provider is None:
            for p in pv.get("Providers", []) or []:
                if AD_NAME_MATCH and AD_NAME_MATCH in (p.get("DisplayName", "") or "").lower():
                    provider = p["ProviderInstanceId"]
                    break
        for se in pv.get("SessionEvaluations", []) or []:
            sid = se.get("SessionId")
            name = se.get("SessionName") or ""
            dur = se.get("DurationSeconds", 0) or 0
            if se.get("EligibilityState") != "Eligible":
                rc = se.get("ReasonCode")
                excl[rc] = excl.get(rc, 0) + 1
                if rc == "AlreadyHasAudioDescription" and sid in ledger:
                    done.append(sid)           # AD arrived: ledger entry can go
                continue
            reason = None if bypass else _hold_reason(sid, dur, ledger, now)
            if reason:
                held.setdefault(reason, []).append((sid, name, dur))
                continue
            eligible.append((sid, name, dur))
            total_dur += dur

    log.info("ad_sweep: eligible=%d held=%s excluded=%s provider=%s minutes=%.0f",
             len(eligible), {k: len(v) for k, v in held.items()}, excl, provider,
             total_dur / 60)
    _log_held(held, ledger)

    if seed_exhausted:
        note = f"seeded exhausted {now.date()} (chronic provider failure)"
        for sid, name, dur in eligible:
            _record(ledger, sid, name, now, exhausted=True, note=note)
            log.info("ad_sweep: SEEDED exhausted %s  %r  %ds", sid, name, int(dur))
        for sid in done:
            ledger.pop(sid, None)
        save_ad_attempts(pipeline.OUT, ledger)
        log.info("ad_sweep: seeded %d sessions as exhausted; ledger now %d entries",
                 len(eligible), len(ledger))
        return _summary(eligible, held, excl)

    if not apply:
        log.info("ad_sweep: DRY-RUN -- %d sessions WOULD get AD. Re-run with --apply.",
                 len(eligible))
        return _summary(eligible, held, excl)

    if provider is None:
        log.error("ad_sweep: no AD provider resolved; set VERBIT_AD_PROVIDER_INSTANCE_ID.")
        return _summary(eligible, held, excl)

    names = {sid: name for sid, name, _ in eligible}
    sched = skip = 0
    for batch in chunks([sid for sid, _, _ in eligible]):
        res = _post(c, "/accessibility/bulk/schedule",
                    {"Type": TYPE, "SessionIds": batch, "ProviderInstanceId": provider})
        sched += res.get("ScheduledCount", 0)
        skip += res.get("SkippedCount", 0)
        results = res.get("Results") or []
        if results:
            for r in results:
                if r.get("Scheduled"):
                    _record(ledger, r.get("SessionId"), r.get("SessionName")
                            or names.get(r.get("SessionId")), now)
                else:
                    log.info("ad_sweep: schedule skipped %s %r reason=%s",
                             r.get("SessionId"), r.get("SessionName"), r.get("ReasonCode"))
        else:   # no per-session results in the response: assume the batch went through
            for sid in batch:
                _record(ledger, sid, names.get(sid), now)
    for sid in done:
        ledger.pop(sid, None)
    save_ad_attempts(pipeline.OUT, ledger)
    log.info("ad_sweep done | scheduled=%d skipped=%d ledger=%d", sched, skip, len(ledger))
    return _summary(eligible, held, excl, sched, skip)


def list_providers():
    """Print every AD provider the bulk API offers on this site. The preview
    endpoint needs at least one session id, so one is borrowed from the first
    course folder found."""
    c = PanoptoClient()
    c._get_token()
    sids = gather_sessions(c, limit_folders=5)
    if not sids:
        print("No sessions found in any current-term course folder; cannot query providers.")
        return
    pv = _post(c, "/accessibility/bulk/preview", {"Type": TYPE, "SessionIds": sids[:1]})
    print("=== Audio-description providers (for .env) ===")
    for p in pv.get("Providers", []) or []:
        print(f"  VERBIT_AD_PROVIDER_INSTANCE_ID={p.get('ProviderInstanceId')}"
              f"    VERBIT_AD_PROVIDER_ID={p.get('ProviderId') or p.get('Id') or ''}"
              f"    # {p.get('DisplayName')}")
    if not pv.get("Providers"):
        print("  (none returned -- is an audio-description provider enabled on this site?)")


def forget(session_ids):
    ledger = load_ad_attempts(pipeline.OUT)
    dropped = 0
    for sid in [s.strip() for s in session_ids.split(",") if s.strip()]:
        if ledger.pop(sid, None) is not None:
            dropped += 1
    save_ad_attempts(pipeline.OUT, ledger)
    log.info("ad_sweep: forgot %d session(s); ledger now %d entries", dropped, len(ledger))
    return {"forgot": dropped, "ledger": len(ledger)}


def show_ledger():
    ledger = load_ad_attempts(pipeline.OUT)
    for sid, e in sorted(ledger.items(), key=lambda kv: kv[1].get("last", "")):
        print(f"{sid}  attempts={e.get('attempts', 0)}  last={(e.get('last') or '-')[:19]}  "
              f"{e.get('name', '')!r}  {e.get('note', '')}")
    print(f"{len(ledger)} entries")
    return {"ledger": len(ledger)}


def main():
    ap = argparse.ArgumentParser(description="Nightly Audio-Description sweep")
    ap.add_argument("--apply", action="store_true", help="Schedule AD (default: dry run).")
    ap.add_argument("--course", help="Limit to one Canvas course id.")
    ap.add_argument("--limit-folders", type=int, help="Cap folders scanned (testing).")
    ap.add_argument("--provider", type=int, help="Override ProviderInstanceId.")
    ap.add_argument("--sessions", help="Comma-separated session GUIDs (on-demand AD; "
                                       "bypasses the attempt ledger holds).")
    ap.add_argument("--ignore-ledger", action="store_true",
                    help="Evaluate/schedule as if the attempt ledger were empty.")
    ap.add_argument("--seed-exhausted", action="store_true",
                    help="Mark every currently-eligible session as exhausted in the "
                         "ledger (no scheduling). One-time cleanup of chronic failures.")
    ap.add_argument("--forget", metavar="GUIDS",
                    help="Comma-separated session GUIDs to drop from the ledger.")
    ap.add_argument("--show-ledger", action="store_true", help="Print the ledger and exit.")
    ap.add_argument("--list-providers", action="store_true",
                    help="Print the audio-description providers on this Panopto site "
                         "(name + ProviderInstanceId for .env) and exit.")
    args = ap.parse_args()

    setup_logging(pipeline.OUT)
    if args.list_providers:
        list_providers()
        return
    if not config.AD_ENABLED and not args.provider:
        log.info("ad_sweep: audio description is not configured "
                 "(VERBIT_AD_PROVIDER_INSTANCE_ID blank or AD_ENABLED=false); skipping.")
        print({"disabled": True})
        return
    try:
        if args.show_ledger:
            summary = show_ledger()
        elif args.forget:
            summary = forget(args.forget)
        else:
            summary = run(apply=args.apply, only_course=args.course,
                          limit_folders=args.limit_folders, provider=args.provider,
                          session_ids=args.sessions, seed_exhausted=args.seed_exhausted,
                          ignore_ledger=args.ignore_ledger)
        print(summary)
    except Exception as e:  # noqa: BLE001 - log + non-zero exit for the scheduled task
        log.exception("ad_sweep failed: %s", e)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
