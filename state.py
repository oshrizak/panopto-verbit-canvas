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
