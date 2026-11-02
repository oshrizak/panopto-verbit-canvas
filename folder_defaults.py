"""Set per-folder defaults that Panopto exposes no REST API for:

  * "Automatically request audio descriptions for new sessions" -> AI-Extended
  * "Meeting Import" -> only if the meeting host has import enabled (Panopto's
    own default; avoids sweeping office hours / advising recordings into course
    folders against the host's intent)

Both live on the same Settings page, so one page visit sets both.

Panopto exposes NO REST API for this folder setting (only captions), so this
drives the Settings page the way the UI does -- an ASP.NET __doPostBack -- from a
headless browser. Auth is handled WITHOUT a login form: it calls Panopto's
/api/v1/auth/legacyLogin with the OAuth token the other scripts already use, gets
the web-session cookie, and injects it into the browser. Nothing to click.

Idempotent: folders already on the target value are skipped. Auto-accepts the
client-side "AD will be requested" confirm() (AD is $0/unlimited on the Verbit
contract). Unsupported internal endpoint -- the ad_sweep safety net guarantees
coverage if a Panopto UI change ever breaks this.

    python folder_defaults.py                # DRY-RUN: report current values
    python folder_defaults.py --apply        # apply to all folders
    python folder_defaults.py --course 50594 --headed   # inspect one
    python folder_defaults.py --apply --no-meeting-import   # AD only
"""
import argparse
import asyncio
import logging

import requests

import config
import pipeline
from logsetup import setup_logging
from panopto_client import PanoptoClient
from course_source import fetch_courses_with_teacher
from state import load_ad_cache, save_ad_cache

log = logging.getLogger("pipeline")
S = config.PANOPTO_SERVER
AD_VALUE = str(config.VERBIT_AD_PROVIDER_INSTANCE_ID or "")
AD_FIELD = "ModalContentPlaceHolder_ADProviderDropDown"
AD_POST_TARGET = "ctl00$ModalContentPlaceHolder$ADProviderDropDown"

# Meeting Import: clicking a radio reveals a Save/Cancel panel, then the Save
# button posts back. Target = "only if the meeting host has import enabled".
MI_RADIO = "ModalContentPlaceHolder_LtiImportAllowedCourseMeetings_Radio"
MI_SAVE = "ModalContentPlaceHolder_SaveLtiImportSettings"
POSTBACK_WAIT_MS = 2500
VERIFY_SSL = getattr(config, "SSL_VERIFY", True)


def _fid(f):
    return getattr(f, "Id", None) or (f.get("Id") if isinstance(f, dict) else None)


def web_session_cookies(client):
    """Bridge the OAuth token to a web-session cookie via legacyLogin. Returns a
    list of Playwright cookie dicts (or [] on failure -> caller aborts, sweep covers)."""
    token = client._get_token()
    sess = requests.Session()
    sess.headers["Authorization"] = f"Bearer {token}"
    try:
        sess.get(f"https://{S}/Panopto/api/v1/auth/legacyLogin",
                 timeout=30, verify=VERIFY_SSL, allow_redirects=True)
    except requests.RequestException as e:
        log.error("legacyLogin failed: %s", e)
        return []
    cookies = []
    for c in sess.cookies:
        cookies.append({
            "name": c.name, "value": c.value,
            "domain": c.domain or S, "path": c.path or "/",
            "secure": True, "httpOnly": False,
        })
    log.info("legacyLogin: obtained %d cookie(s)", len(cookies))
    return cookies


async def _get_frame(page, guid):
    url = (f"https://{S}/Panopto/Pages/Sessions/List.aspx#folderID=%22{guid}%22"
           f"&modalPage=%22FolderSettings%22&modalParams=%22id%3D{guid}%22")
    await page.goto(url, wait_until="load", timeout=60000)
    el = await page.wait_for_selector("#modalIframe", timeout=30000)
    for _ in range(30):
        frame = await el.content_frame()
        if frame and await frame.query_selector(f"#{AD_FIELD}"):
            return frame
        await page.wait_for_timeout(500)
    raise RuntimeError("AD dropdown not found (not logged in, or UI changed)")


async def set_folder(context, guid, dry_run, do_meeting_import=True):
    res = {"guid": guid, "before": None, "after": None, "skipped": False,
           "mi_before": None, "mi_changed": False, "err": None}
    page = await context.new_page()
    try:
        frame = await _get_frame(page, guid)
        res["before"] = await frame.eval_on_selector(f"#{AD_FIELD}", "e=>e.value")
        need_ad = res["before"] != AD_VALUE

        need_mi = False
        if do_meeting_import:
            try:
                res["mi_before"] = await frame.eval_on_selector(
                    f"#{MI_RADIO}", "e=>e.checked")
                need_mi = not res["mi_before"]
            except Exception:  # noqa: BLE001 - folder without the LTI panel
                res["mi_before"] = None

        if not need_ad and not need_mi:
            res["skipped"] = True
            res["after"] = AD_VALUE
        elif not dry_run:
            if need_ad:
                await frame.evaluate(
                    """(a) => {
                        window.confirm = () => true;
                        const s = document.getElementById(a.field);
                        s.value = a.val;
                        window.__doPostBack(a.target, '');
                    }""",
                    {"field": AD_FIELD, "val": AD_VALUE, "target": AD_POST_TARGET},
                )
                await page.wait_for_timeout(POSTBACK_WAIT_MS)
                # the postback re-renders the iframe -- re-acquire it
                try:
                    el = await page.wait_for_selector("#modalIframe", timeout=10000)
                    frame = await el.content_frame()
                    res["after"] = await frame.eval_on_selector(f"#{AD_FIELD}", "e=>e.value")
                except Exception:  # noqa: BLE001
                    res["after"] = AD_VALUE
            else:
                res["after"] = res["before"]

            if need_mi:
                # click the radio (reveals the Save panel), then Save
                await frame.evaluate(
                    """(a) => {
                        window.confirm = () => true;
                        const r = document.getElementById(a.radio);
                        if (r) { r.click(); }
                        const b = document.getElementById(a.save);
                        if (b) { b.click(); }
                    }""",
                    {"radio": MI_RADIO, "save": MI_SAVE},
                )
                await page.wait_for_timeout(POSTBACK_WAIT_MS)
                res["mi_changed"] = True
        else:
            res["after"] = res["before"]
    except Exception as e:  # noqa: BLE001
        res["err"] = str(e)[:160]
    finally:
        await page.close()
    return res


async def run_async(cookies, guids, dry_run, headless, workers,
                    do_meeting_import=True):
    from playwright.async_api import async_playwright
    results = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(ignore_https_errors=not VERIFY_SSL)
        await context.add_cookies(cookies)
        sem = asyncio.Semaphore(workers)
        done = {"n": 0}

        async def one(g):
            async with sem:
                r = await set_folder(context, g, dry_run, do_meeting_import)
                results.append(r)
                done["n"] += 1
                if done["n"] % 25 == 0:
                    log.info("ad-default: %d/%d", done["n"], len(guids))
                if r["err"]:
                    log.warning("ad-default %s: %s", g, r["err"])

        await asyncio.gather(*[one(g) for g in guids])
        await browser.close()
    return results


def main():
    ap = argparse.ArgumentParser(description="Set per-folder AD + Meeting Import defaults")
    ap.add_argument("--apply", action="store_true", help="Make changes (default: dry run).")
    ap.add_argument("--course", help="One Canvas course id.")
    ap.add_argument("--limit", type=int, help="Cap folders (testing).")
    ap.add_argument("--headed", action="store_true", help="Show the browser.")
    ap.add_argument("--workers", type=int, default=4, help="Concurrent pages (default 4).")
    ap.add_argument("--no-meeting-import", action="store_true",
                    help="Only set the AD default; leave Meeting Import alone.")
    ap.add_argument("--no-cache", action="store_true",
                    help="Ignore the cache and re-check every folder.")
    args = ap.parse_args()

    setup_logging(pipeline.OUT)
    dry = not args.apply
    if not config.AD_ENABLED:
        log.info("folder_defaults: audio description is not configured "
                 "(VERBIT_AD_PROVIDER_INSTANCE_ID blank or AD_ENABLED=false); skipping.")
        print({"disabled": True})
        return
    if not config.FOLDER_DEFAULTS_MEETING_IMPORT:
        args.no_meeting_import = True

    client = PanoptoClient()
    cookies = web_session_cookies(client)
    if not cookies:
        log.error("No web session (legacyLogin) -- skipping AD folder default this run. "
                  "ad_sweep still guarantees AD coverage.")
        print({"folders": 0, "error": "legacyLogin failed"})
        return

    if args.course:
        f = client.get_course_folder_by_external_id(args.course)
        guids = [_fid(f)] if f else []
    else:
        rows = fetch_courses_with_teacher()
        idx = client.build_course_folder_index([r["canvas_course_id"] for r in rows])
        guids = [_fid(v) for v in idx.values()]
        if args.limit:
            guids = guids[:args.limit]
    guids = [g for g in guids if g]
    log.info("ad-default: %d folders | target=%s | %s", len(guids), AD_VALUE,
             "DRY-RUN" if dry else "APPLY")

    # Folders already confirmed on the target provider are skipped: reading the
    # value costs a browser page load, so this is ~20 minutes vs. seconds.
    cache = set() if args.no_cache else load_ad_cache(pipeline.OUT)
    ckey = f"{AD_VALUE}:{'mi' if not args.no_meeting_import else 'nomi'}"
    cached = [g for g in guids if f"{g}:{ckey}" in cache]
    todo = [g for g in guids if f"{g}:{ckey}" not in cache]
    if cached:
        log.info("ad-default: %d cached as already set; checking %d",
                 len(cached), len(todo))
    if not todo:
        summary = {"folders": len(guids), "already_set": len(cached),
                   ("would_change" if dry else "changed"): 0,
                   "errors": 0, "from_cache": len(cached)}
        log.info("ad-default done | %s", summary)
        print(summary)
        return

    workers = 1 if args.course else args.workers
    results = asyncio.run(run_async(cookies, todo, dry, not args.headed, workers,
                                    not args.no_meeting_import))

    # Persist confirmations. Apply-mode only, so dry runs stay side-effect free.
    if not dry:
        for r in results:
            if not r["err"] and (r["skipped"] or r.get("after") == AD_VALUE):
                cache.add(f"{r['guid']}:{ckey}")
        save_ad_cache(pipeline.OUT, cache)
        log.info("ad-default: cache saved (%d folders confirmed)", len(cache))

    changed = sum(1 for r in results if not r["skipped"] and r.get("after") == AD_VALUE)
    would = sum(1 for r in results if dry and not r["skipped"] and not r["err"])
    already = sum(1 for r in results if r["skipped"])
    errs = sum(1 for r in results if r["err"])
    summary = {"folders": len(guids), "already_set": already + len(cached),
               ("would_change" if dry else "changed"): (would if dry else changed),
               "meeting_import_set": sum(1 for r in results if r.get("mi_changed")),
               "errors": errs, "from_cache": len(cached)}
    log.info("ad-default done | %s", summary)
    print(summary)


if __name__ == "__main__":
    main()
