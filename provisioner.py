"""Bulk folder provisioner (optional companion to the main pipeline).

For every current-term course with NO Panopto folder yet, this runs the Canvas
LTI launch *as the instructor* (headless browser) to provision the folder, then
sets Verbit. Panopto restricts provisioning to the LMS integration, so the
folder must be created by a real LTI 1.3 launch — done here via Canvas
"Act as User" + Playwright.

Two phases for speed + safety:
  1. PROVISION (parallel) — launch `--workers` courses concurrently (async
     Playwright). Pure browser work, no shared API state.
  2. VERBIT (serial, rate-limited) — batch-find the new folders and set Verbit
     through the client's 5/sec-safe limiter.

  REQUIREMENTS
    * Canvas token needs the "Users - act as" permission.
    * pip install playwright  &&  python -m playwright install chromium
    * PANOPTO_LTI_TOOL_ID set in .env.

  VALIDATE FIRST:
    python provisioner.py --course <id> --headed        # watch one course
    python provisioner.py --limit 20 --workers 6         # test concurrency
  FULL RUN:
    python provisioner.py                                # all, default 6 workers

Idempotent: courses that already have a folder are skipped. Verbit policy matches
the pipeline (only empty / Automatic Machine Captions changed; human/AST left).
"""
import argparse
import asyncio
import logging
import time

import requests

import config
from course_source import fetch_courses_with_teacher
from panopto_client import PanoptoClient
from logsetup import setup_logging

log = logging.getLogger("pipeline")

LAUNCH_SETTLE_MS = 1500   # brief settle after load; Phase 2 verifies separately

def sessionless_launch_url(course_id, user_id, retries=3):
    """Canvas sessionless launch URL for the Panopto tool, acting as the
    instructor. Self-authenticating (carries a session token).

    Retries transient errors (429 / 5xx) with backoff; fails fast on permanent
    ones (e.g. 403 'user not authorized' — an instructor who can't be acted-as)."""
    url = f"{config.CANVAS_BASE_URL}/api/v1/courses/{course_id}/external_tools/sessionless_launch"
    headers = {"Authorization": f"Bearer {config.CANVAS_API_TOKEN}"}
    params = {"id": config.PANOPTO_LTI_TOOL_ID, "as_user_id": user_id}
    for attempt in range(retries):
        r = requests.get(url, headers=headers, params=params, timeout=30)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
            time.sleep(2 ** attempt)
            continue
        break
    r.raise_for_status()
    return r.json()["url"]


def self_launch_url(course_id, retries=3):
    """Launch URL for the token owner (no as_user_id). Canvas refuses act-as
    when the target's permissions aren't a subset of the caller's, so courses
    whose only instructors are admins can never provision via masquerade --
    a root-admin token can still launch as itself."""
    url = f"{config.CANVAS_BASE_URL}/api/v1/courses/{course_id}/external_tools/sessionless_launch"
    headers = {"Authorization": f"Bearer {config.CANVAS_API_TOKEN}"}
    params = {"id": config.PANOPTO_LTI_TOOL_ID}
    for attempt in range(retries):
        r = requests.get(url, headers=headers, params=params, timeout=30)
        if r.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
            time.sleep(2 ** attempt)
            continue
        break
    r.raise_for_status()
    return r.json()["url"]


def _folder_id(folder):
    return getattr(folder, "Id", None) or (folder.get("Id") if isinstance(folder, dict) else None)


# ---------------- Phase 1: parallel browser launches ----------------
async def _launch_all(todo, headless, workers, no_self_fallback=False):
    from playwright.async_api import async_playwright

    sem = asyncio.Semaphore(workers)
    done = {"n": 0}
    total = len(todo)
    results = {}   # cid -> error or None

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)

        async def one(row):
            cid = str(row["canvas_course_id"])
            # Every teacher on the course, lowest id first. Canvas refuses
            # act-as for users who outrank the token (admins/designers), so a
            # 403 on one instructor must not condemn the course -- try the next.
            uids = [u.strip() for u in str(row.get("teacher_ids")
                    or row.get("teacher_user_id") or "").split(",") if u.strip()]
            async with sem:
                err = None
                for i, uid in enumerate(uids):
                    try:
                        url = await asyncio.to_thread(sessionless_launch_url, cid, uid)
                        ctx = await browser.new_context()
                        try:
                            page = await ctx.new_page()
                            await page.goto(url, wait_until="load", timeout=60000)
                            await page.wait_for_timeout(LAUNCH_SETTLE_MS)
                        finally:
                            await ctx.close()
                        err = None
                        if i:
                            log.info("launch %s: succeeded on teacher %s "
                                     "(after %d refused)", cid, uid, i)
                        break
                    except Exception as e:  # noqa: BLE001
                        err = str(e)
                        continue
                if err and not no_self_fallback:
                    # every instructor refused -> launch as the token owner
                    try:
                        url = await asyncio.to_thread(self_launch_url, cid)
                        ctx = await browser.new_context()
                        try:
                            page = await ctx.new_page()
                            await page.goto(url, wait_until="load", timeout=60000)
                            await page.wait_for_timeout(LAUNCH_SETTLE_MS)
                        finally:
                            await ctx.close()
                        err = None
                        log.info("launch %s: provisioned as token owner "
                                 "(all %d instructor(s) refused)", cid, len(uids))
                    except Exception as e:  # noqa: BLE001
                        err = str(e)
                results[cid] = err
                done["n"] += 1
                if done["n"] % 50 == 0:
                    log.info("launch progress: %d/%d", done["n"], total)
                if err:
                    log.warning("launch %s: %s", cid, err[:150])

        await asyncio.gather(*[one(r) for r in todo])
        await browser.close()
    return results


def run(limit=None, only_course=None, headless=True, set_verbit=True, workers=6,
        no_self_fallback=False):
    if set_verbit:
        config.require_caption_provider()
    if not config.PANOPTO_LTI_TOOL_ID:
        raise RuntimeError("PANOPTO_LTI_TOOL_ID is not set in .env (python discover.py prints it).")
    pan = PanoptoClient()
    rows = fetch_courses_with_teacher()
    if only_course:
        rows = [r for r in rows if str(r["canvas_course_id"]) == str(only_course)]
    log.info("provisioner: %d current-term courses with a teacher", len(rows))

    provisioned = pan.build_course_folder_index([r["canvas_course_id"] for r in rows])
    todo = [r for r in rows if str(r["canvas_course_id"]) not in provisioned]
    if limit:
        todo = todo[:limit]
    log.info("provisioner: %d already provisioned, %d to provision (workers=%d)",
             len(provisioned), len(todo), workers)

    # PHASE 1 — parallel launches
    t0 = time.time()
    launch_results = asyncio.run(_launch_all(todo, headless, workers,
                                            no_self_fallback)) if todo else {}
    log.info("phase 1 (launches) done in %.0fs", time.time() - t0)

    # PHASE 2 — confirm provisioning + set Verbit (serial, rate-limited)
    made = verbit_set = failed = 0
    new_index = pan.build_course_folder_index([r["canvas_course_id"] for r in todo]) if todo else {}
    for r in todo:
        cid = str(r["canvas_course_id"])
        folder = new_index.get(cid)
        if not folder:
            failed += 1
            continue
        made += 1
        if set_verbit:
            try:
                fid = _folder_id(folder)
                pid, _ = pan.get_folder_caption_provider(fid)
                replaceable = (pid is None) or (pid in config.REPLACEABLE_PROVIDER_IDS)
                if fid and pid != config.VERBIT_PROVIDER_ID and replaceable:
                    pan.set_folder_caption_provider(fid, config.VERBIT_PROVIDER_ID)
                    verbit_set += 1
            except Exception as e:  # noqa: BLE001 - one folder never stops the run
                log.warning("verbit %s: %s", cid, e)

    summary = {"to_provision": len(todo), "provisioned": made,
               "verbit_set": verbit_set, "failed": failed}
    log.info("provisioner done | %s", summary)
    return summary


def main():
    ap = argparse.ArgumentParser(description="Provision Panopto folders for unprovisioned courses")
    ap.add_argument("--limit", type=int, default=None, help="Provision at most N courses.")
    ap.add_argument("--course", default=None, help="Only this canvas_course_id (validation).")
    ap.add_argument("--workers", type=int, default=6, help="Concurrent browser launches (default 6).")
    ap.add_argument("--headed", action="store_true", help="Show the browser (debug/validation).")
    ap.add_argument("--no-verbit", action="store_true", help="Provision only; don't set Verbit.")
    ap.add_argument("--no-self-fallback", action="store_true",
                    help="Don't fall back to launching as the token owner when all "
                         "instructors refuse act-as.")
    args = ap.parse_args()

    _, logfile = setup_logging(__import__("pipeline").OUT)
    # a single course is easier to watch un-parallelized
    workers = 1 if args.course else args.workers
    summary = run(limit=args.limit, only_course=args.course, headless=not args.headed,
                  set_verbit=not args.no_verbit, workers=workers,
                  no_self_fallback=args.no_self_fallback)
    print(summary)
    print(f"Log: {logfile}")


if __name__ == "__main__":
    main()
