"""Connection / credential preflight check.

Run this BEFORE the real pipeline to verify each credential set independently:

    python preflight.py

It never writes anything. Each check reports PASS / FAIL / SKIP on its own, so
you can validate the course source + Canvas now and Panopto once the
service account exists.
"""
import sys

import config


def _ok(msg):   print(f"  \033[92mPASS\033[0m  {msg}")
def _bad(msg):  print(f"  \033[91mFAIL\033[0m  {msg}")
def _skip(msg): print(f"  \033[93mSKIP\033[0m  {msg}")


def check_source():
    print(f"Course source ({config.COURSE_SOURCE})")
    if config.COURSE_SOURCE == "db":
        if not config.DB_NAME:
            return _skip("DB_NAME not set")
        try:
            import db_source
            conn = db_source.connect()
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT COUNT(*) AS n FROM prov_courses c JOIN prov_terms tm "
                    "ON c.term_id = tm.term_id "
                    "WHERE CAST(tm.end_date AS DATE) >= CURDATE() AND c.status <> 'deleted'")
                n = cur.fetchone()["n"]
            conn.close()
            _ok(f"connected; {n} current-term, non-deleted courses in scope")
        except Exception as e:  # noqa: BLE001
            _bad(f"{type(e).__name__}: {e}")
        return
    if config.COURSE_SOURCE != "canvas":
        return _bad(f"COURSE_SOURCE must be 'canvas' or 'db', not {config.COURSE_SOURCE!r}")
    if not config.CANVAS_API_TOKEN:
        return _skip("CANVAS_API_TOKEN not set")
    try:
        import canvas_source
        from canvas_client import CanvasClient
        terms = canvas_source.terms_in_scope(CanvasClient(), "current")
        if not terms:
            _bad("no current terms found under the root account (terms need an end "
                 "date, or set CANVAS_TERM_IDS)")
        else:
            _ok(f"{len(terms)} current term(s): "
                + ", ".join(t.get("name") or k for k, t in terms.items()))
    except Exception as e:  # noqa: BLE001
        _bad(f"{type(e).__name__}: {e}")


def check_canvas():
    print("Canvas")
    if not config.CANVAS_API_TOKEN:
        return _skip("CANVAS_API_TOKEN not set")
    try:
        import requests
        r = requests.get(
            f"{config.CANVAS_BASE_URL}/api/v1/users/self",
            headers={"Authorization": f"Bearer {config.CANVAS_API_TOKEN}"}, timeout=15)
        r.raise_for_status()
        who = r.json()
        _ok(f"token valid; authenticated as {who.get('name')} (id {who.get('id')})")
    except Exception as e:  # noqa: BLE001
        _bad(f"{type(e).__name__}: {e}")


def check_panopto():
    print("Panopto")
    if not (config.PANOPTO_USERNAME and config.PANOPTO_PASSWORD):
        return _skip("PANOPTO_USERNAME/PASSWORD not set "
                     "(waiting on the local service account)")
    try:
        from panopto_client import PanoptoClient
        pan = PanoptoClient()
        token = pan._get_token()
        _ok(f"OAuth2 token acquired (len {len(token)})")
    except Exception as e:  # noqa: BLE001
        _bad(f"OAuth2 token: {type(e).__name__}: {e}")
        return
    # REST smoke test
    try:
        import requests
        r = requests.get(
            f"https://{config.PANOPTO_SERVER}/Panopto/api/v1/folders/search",
            headers={"Authorization": f"Bearer {pan._token}"},
            params={"searchQuery": "test"}, timeout=20)
        r.raise_for_status()
        _ok("REST reachable (GET /api/v1/folders/search)")
    except Exception as e:  # noqa: BLE001
        _bad(f"REST: {type(e).__name__}: {e}")
    # SOAP 4.6 external-context folder lookup
    try:
        pan._soap_client("SessionManagement")
        _ok("SOAP 4.6 SessionManagement WSDL loaded (legacy UserKey/Password auth)")
    except Exception as e:  # noqa: BLE001
        _bad(f"SOAP: {type(e).__name__}: {e}")


def main():
    print(f"Preflight - Panopto/Verbit pipeline\n{'=' * 40}")
    check_source()
    check_canvas()
    check_panopto()
    print("=" * 40)
    print("Fill any SKIPs and re-run. All PASS => safe to run: "
          "python main.py --dry-run --limit 25")


if __name__ == "__main__":
    main()
