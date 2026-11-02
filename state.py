"""Persistent state: the tab cache.

Once a course's Panopto nav tab is enabled it stays enabled, so we remember
which courses are done and skip the Canvas call on later runs. This turns the
per-course Canvas sweep (~2,500 calls) into near-zero after the first run.

Only apply-mode runs write the cache; dry runs read it but never persist, so a
dry run stays completely side-effect free.
"""
import json
from pathlib import Path


def _path(out_dir):
    return Path(out_dir) / "state" / "enabled_tabs.json"


def load_tab_cache(out_dir):
    p = _path(out_dir)
    if p.exists():
        try:
            return set(json.loads(p.read_text()))
        except Exception:  # noqa: BLE001 - corrupt cache = start fresh
            return set()
    return set()


def save_tab_cache(out_dir, cache):
    p = _path(out_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sorted(cache)))


# ----- course-copy reconciliation cache -----
# Records courses that are "settled" for course-copy purposes: their folder
# already has content, was populated by us, or has no source to pull from.
# Once settled, we skip the (slower) emptiness + content-migration checks on
# later runs. Courses that are empty-but-waiting-for-a-source are deliberately
# NOT cached, so they get re-checked each night until their source appears.

def _copy_path(out_dir):
    return Path(out_dir) / "state" / "coursecopy_done.json"


def load_copy_cache(out_dir):
    p = _copy_path(out_dir)
    if p.exists():
        try:
            return set(json.loads(p.read_text()))
        except Exception:  # noqa: BLE001 - corrupt cache = start fresh
            return set()
    return set()


def save_copy_cache(out_dir, cache):
    p = _copy_path(out_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sorted(cache)))


# ----- audio-description folder-default cache -----
# Reading a folder's AD default costs a full browser page load (Panopto exposes
# no API for it), so ~2,000 folders take ~20 minutes even when nothing changed.
# Once a folder is confirmed on the target provider that fact is stable, so we
# remember it and skip the page load next run. Keyed by
# "<folder_id>:<provider_instance_id>", so changing the target provider in .env
# automatically invalidates every entry.

def _ad_path(out_dir):
    return Path(out_dir) / "state" / "ad_default_done.json"


def load_ad_cache(out_dir):
    p = _ad_path(out_dir)
    if p.exists():
        try:
            return set(json.loads(p.read_text()))
        except Exception:  # noqa: BLE001 - corrupt cache = start fresh
            return set()
    return set()


def save_ad_cache(out_dir, cache):
    p = _ad_path(out_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(sorted(cache)))


# ----- audio-description sweep attempt ledger -----
# Panopto reports a session as "Eligible" for AD again the moment a provider
# request errors (Verbit rejects audio-only Zoom imports with "no video
# source"), so ad_sweep.py remembers what it has already ordered and stops
# re-ordering the same failing sessions every night. Shape:
#   {session_id: {"attempts": n, "first": iso, "last": iso,
#                 "name": str, "note": str}}
# Only apply-mode / --seed-exhausted / --forget runs write it.

def _ad_attempts_path(out_dir):
    return Path(out_dir) / "state" / "ad_sweep_attempts.json"


def load_ad_attempts(out_dir):
    p = _ad_attempts_path(out_dir)
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001 - corrupt ledger = start fresh
            return {}
    return {}


def save_ad_attempts(out_dir, ledger):
    p = _ad_attempts_path(out_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(ledger, indent=1, sort_keys=True), encoding="utf-8")


# ----- Zoom Faculty group sync cache -----
# zoom_group_sync.py resolves each teacher's login_id to a Panopto user GUID
# once (GetUserByKey) and remembers it here, together with the logins that do
# not exist in Panopto yet (never signed in) and the GUIDs the sync itself
# added to the group (the only ones it will ever remove). Shape:
#   {"resolved": {login: {"id","key","name","resolved"}},
#    "unresolved": {login: {"first_seen","last_tried","tries"}},
#    "managed": [guid, ...], "last_apply": iso}

def _zoom_sync_path(out_dir):
    return Path(out_dir) / "state" / "zoom_faculty_sync.json"


def load_zoom_sync_state(out_dir):
    p = _zoom_sync_path(out_dir)
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001 - corrupt cache = start fresh
            return {}
    return {}


def save_zoom_sync_state(out_dir, st):
    p = _zoom_sync_path(out_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(st, indent=1, sort_keys=True), encoding="utf-8")
