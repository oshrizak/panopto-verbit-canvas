"""Nightly "Zoom Faculty" group sync.

Keeps the Panopto internal user group that the Zoom integration is allowed to
import recordings for (default name "Zoom Faculty") in step with the teachers
of record on current-term courses.

Source of truth: the same course source the rest of the pipeline reads
(course_source: Canvas API or the provisioning DB). "Current term" is the
pipeline's self-advancing rule: term end date >= today. Role: teacher. One
row per distinct login_id.

Identity: a faculty member's Panopto account is "<prefix><login_id>", e.g.
"sso\\ab1234" (prefix = ZOOM_FACULTY_USER_PREFIX, default the personal-
folder prefix). Each login is resolved to a Panopto user GUID with SOAP
UserManagement.GetUserByKey. Someone who has never signed in to Panopto does
not exist there yet: they are reported as unresolved and retried every night;
once found, the GUID is cached in output/state/zoom_faculty_sync.json.

Membership: the group is found by name (GetGroupsByName) or by
ZOOM_FACULTY_GROUP_ID; current members come from GetUsersInGroup; missing
faculty are added with AddMembersToInternalGroup (batches of 100). Removal is
opt-in (--remove or ZOOM_FACULTY_REMOVE=true) and only ever touches members
this sync added itself who no longer teach a current-term course, never the
accounts someone added by hand, and never logins in ZOOM_FACULTY_KEEP.

    python zoom_group_sync.py                 # DRY-RUN: adds / removes / unresolved
    python zoom_group_sync.py --apply         # add missing faculty
    python zoom_group_sync.py --apply --remove
    python zoom_group_sync.py --limit 50      # cap new GetUserByKey lookups (testing)
    python zoom_group_sync.py --show-state    # print the cache and exit

Every run writes output/zoom_faculty_sync.csv (one row per planned/applied
action) so the add list can be reviewed before --apply. A dry run also saves
the login-to-GUID lookup cache (local, harmless) so the following --apply does
not repeat a thousand lookups; group membership is only changed by --apply.
"""
import argparse
import csv
import logging
import time
from datetime import datetime

import zeep

import config
import course_source
import pipeline
from logsetup import setup_logging
from panopto_client import PanoptoClient
from state import load_zoom_sync_state, save_zoom_sync_state

log = logging.getLogger("pipeline")

ARRAYS_NS = "{http://schemas.microsoft.com/2003/10/Serialization/Arrays}"
SOAP_MIN_INTERVAL = 0.25        # stay well under Panopto's request cap
ADD_BATCH = 100

# ---------------- Panopto SOAP helpers ----------------
def _guids(result):
    """ArrayOfguid comes back as an object with .guid (or a bare list / None)."""
    if result is None:
        return []
    if isinstance(result, list):
        return [str(g) for g in result]
    return [str(g) for g in (getattr(result, "guid", None) or [])]


def _items(result, attr):
    if result is None:
        return []
    if isinstance(result, list):
        return result
    return list(getattr(result, attr, None) or [])


class GroupSync:
    def __init__(self, pan):
        self.pan = pan
        self.client = pan._soap_client("UserManagement")
        self.auth = pan._auth_info(self.client)
        self._array_of_guid = self.client.get_type(ARRAYS_NS + "ArrayOfguid")
        self._last = 0.0

    def _throttle(self):
        wait = SOAP_MIN_INTERVAL - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def find_group(self):
        gid = (getattr(config, "ZOOM_FACULTY_GROUP_ID", "") or "").strip()
        name = getattr(config, "ZOOM_FACULTY_GROUP_NAME", "Zoom Faculty")
        if gid:
            self._throttle()
            g = self.pan._soap_retry(self.client.service.GetGroup, auth=self.auth, groupId=gid)
            return g
        self._throttle()
        res = self.pan._soap_retry(self.client.service.GetGroupsByName,
                                   auth=self.auth, groupName=name)
        groups = _items(res, "Group")
        exact = [g for g in groups if (getattr(g, "Name", "") or "").strip().lower() == name.lower()]
        if len(exact) == 1:
            return exact[0]
        if not exact:
            log.error("zoom_group_sync: no group named %r (search returned %d: %s)",
                      name, len(groups), [getattr(g, "Name", "") for g in groups][:10])
            return None
        log.error("zoom_group_sync: %d groups named %r; set ZOOM_FACULTY_GROUP_ID to pick one: %s",
                  len(exact), name, [str(getattr(g, "Id", "")) for g in exact])
        return None

    def members(self, group_id):
        self._throttle()
        res = self.pan._soap_retry(self.client.service.GetUsersInGroup,
                                   auth=self.auth, groupId=group_id)
        return set(_guids(res))

    def user_by_key(self, user_key):
        """Panopto User for a username like 'sso\\ab1234', or None."""
        self._throttle()
        try:
            return self.pan._soap_retry(self.client.service.GetUserByKey,
                                        auth=self.auth, userKey=user_key)
        except zeep.exceptions.Fault as e:
            log.debug("GetUserByKey %s fault: %s", user_key, e)
            return None

    def users(self, guids):
        """Users for a list of GUIDs (names for the removal report)."""
        out = {}
        for i in range(0, len(guids), ADD_BATCH):
            self._throttle()
            res = self.pan._soap_retry(self.client.service.GetUsers, auth=self.auth,
                                       userIds=self._array_of_guid(guid=guids[i:i + ADD_BATCH]))
            for u in _items(res, "User"):
                out[str(u.UserId)] = u
        return out

    def add(self, group_id, guids):
        for i in range(0, len(guids), ADD_BATCH):
            self._throttle()
            self.pan._soap_retry(self.client.service.AddMembersToInternalGroup,
                                 auth=self.auth, groupId=group_id,
                                 memberIds=self._array_of_guid(guid=guids[i:i + ADD_BATCH]))

    def remove(self, group_id, guids):
        for i in range(0, len(guids), ADD_BATCH):
            self._throttle()
            self.pan._soap_retry(self.client.service.RemoveMembersFromInternalGroup,
                                 auth=self.auth, groupId=group_id,
                                 memberIds=self._array_of_guid(guid=guids[i:i + ADD_BATCH]))


# ---------------- the sync ----------------
def _now():
    return datetime.now().replace(microsecond=0).isoformat()


def run(apply=False, remove=None, limit=None):
    if remove is None:
        remove = bool(getattr(config, "ZOOM_FACULTY_REMOVE", False))
    prefix = getattr(config, "ZOOM_FACULTY_USER_PREFIX", None) or config.PANOPTO_PERSONAL_FOLDER_PREFIX
    keep = set(getattr(config, "ZOOM_FACULTY_KEEP", set()) or set())

    faculty = course_source.fetch_faculty()
    log.info("zoom_group_sync: %d distinct current-term teachers from %s", len(faculty),
             course_source.describe())

    pan = PanoptoClient()
    gs = GroupSync(pan)
    group = gs.find_group()
    if group is None:
        return {"error": "group not found"}
    gid = str(group.Id)
    log.info("zoom_group_sync: group %r id=%s type=%s", getattr(group, "Name", ""), gid,
             getattr(group, "GroupType", ""))

    members = gs.members(gid)
    log.info("zoom_group_sync: group currently has %d members", len(members))

    st = load_zoom_sync_state(pipeline.OUT)
    resolved = st.setdefault("resolved", {})      # login -> {"id","key","name","resolved"}
    unresolved = st.setdefault("unresolved", {})  # login -> {"first_seen","last_tried","tries"}
    managed = set(st.setdefault("managed", []))   # GUIDs this sync added

    # Resolve logins we have not seen before (or that were unresolved last time).
    todo = [l for l in sorted(faculty) if l not in resolved]
    if limit:
        todo = todo[:limit]
    found = missing = 0
    for i, login in enumerate(todo, 1):
        key = f"{prefix}{login}"
        u = gs.user_by_key(key)
        uid = str(getattr(u, "UserId", "") or "") if u is not None else ""
        if uid and uid != "00000000-0000-0000-0000-000000000000":
            resolved[login] = {"id": uid, "key": key,
                               "name": f"{getattr(u, 'FirstName', '') or ''} {getattr(u, 'LastName', '') or ''}".strip(),
                               "resolved": _now()}
            unresolved.pop(login, None)
            found += 1
        else:
            e = unresolved.setdefault(login, {"first_seen": _now(), "tries": 0})
            e["tries"] = int(e.get("tries", 0)) + 1
            e["last_tried"] = _now()
            missing += 1
        if i % 100 == 0:
            log.info("zoom_group_sync: resolved %d/%d logins (%d found, %d not in Panopto yet)",
                     i, len(todo), found, missing)
    log.info("zoom_group_sync: lookups this run: %d found, %d not in Panopto yet; "
             "cache now %d resolved, %d unresolved", found, missing, len(resolved),
             len([l for l in faculty if l in unresolved]))

    desired = {}
    for login, info in faculty.items():
        r = resolved.get(login)
        if r:
            desired[r["id"]] = login
    adds = [g for g in desired if g not in members]
    keep_ids = {resolved[l]["id"] for l in keep if l in resolved}
    removes = [g for g in managed if g in members and g not in desired and g not in keep_ids] if remove else []

    log.info("zoom_group_sync: desired=%d in_group=%d to_add=%d to_remove=%d (remove=%s)",
             len(desired), len(members), len(adds), len(removes), remove)

    rem_names = gs.users(removes) if removes else {}
    rows = []
    for g in adds:
        login = desired[g]
        rows.append(["add", login, faculty[login]["name"], faculty[login]["email"], g])
    for g in removes:
        u = rem_names.get(g)
        rows.append(["remove", getattr(u, "UserKey", "") if u else "",
                     f"{getattr(u, 'FirstName', '') or ''} {getattr(u, 'LastName', '') or ''}".strip() if u else "",
                     getattr(u, "Email", "") if u else "", g])
    for login in sorted(faculty):
        if login in unresolved and login not in resolved:
            rows.append(["unresolved", login, faculty[login]["name"], faculty[login]["email"], ""])
    csv_path = pipeline.OUT / "zoom_faculty_sync.csv"
    pipeline.OUT.mkdir(exist_ok=True)
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["action", "login_id", "name", "email", "panopto_user_id"])
        w.writerows(rows)
    log.info("zoom_group_sync: report written to %s", csv_path)

    summary = {"faculty": len(faculty), "resolved": len(desired),
               "unresolved": len([l for l in faculty if l not in resolved]),
               "in_group": len(members), "to_add": len(adds), "to_remove": len(removes),
               "added": 0, "removed": 0, "report": str(csv_path)}

    if not apply:
        # The lookup cache is local and harmless, so keep it even on a dry run
        # (the next --apply then skips ~all GetUserByKey calls). Membership
        # bookkeeping ("managed", "last_apply") changes only under --apply.
        save_zoom_sync_state(pipeline.OUT, st)
        log.info("zoom_group_sync: DRY-RUN -- %d would be added, %d removed. Re-run with --apply.",
                 len(adds), len(removes))
        return summary

    if adds:
        gs.add(gid, adds)
        managed.update(adds)
        summary["added"] = len(adds)
    if removes:
        gs.remove(gid, removes)
        managed.difference_update(removes)
        summary["removed"] = len(removes)
    st["managed"] = sorted(managed)
    st["last_apply"] = _now()
    save_zoom_sync_state(pipeline.OUT, st)
    log.info("zoom_group_sync done | added=%d removed=%d managed=%d",
             summary["added"], summary["removed"], len(managed))
    return summary


def show_state():
    st = load_zoom_sync_state(pipeline.OUT)
    print(f"resolved: {len(st.get('resolved', {}))}  unresolved: {len(st.get('unresolved', {}))}  "
          f"managed: {len(st.get('managed', []))}  last_apply: {st.get('last_apply', '-')}")
    for login, e in sorted(st.get("unresolved", {}).items()):
        print(f"  unresolved {login}  tries={e.get('tries')}  first_seen={e.get('first_seen', '')[:10]}")
    return {"resolved": len(st.get("resolved", {})), "unresolved": len(st.get("unresolved", {}))}


def main():
    ap = argparse.ArgumentParser(description="Sync current-term faculty into the Zoom Faculty group")
    ap.add_argument("--apply", action="store_true", help="Write changes (default: dry run).")
    ap.add_argument("--remove", action="store_true",
                    help="Also remove members this sync added who no longer teach a current-term course.")
    ap.add_argument("--limit", type=int, help="Cap new user lookups this run (testing).")
    ap.add_argument("--show-state", action="store_true", help="Print the cache and exit.")
    args = ap.parse_args()

    setup_logging(pipeline.OUT)
    if not config.ZOOM_FACULTY_SYNC and not args.show_state:
        log.info("zoom_group_sync: disabled (ZOOM_FACULTY_SYNC=false); skipping.")
        print({"disabled": True})
        return
    try:
        if args.show_state:
            summary = show_state()
        else:
            summary = run(apply=args.apply, remove=True if args.remove else None, limit=args.limit)
        print(summary)
        if "error" in summary:
            raise SystemExit(1)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 - log + non-zero exit for the scheduled task
        log.exception("zoom_group_sync failed: %s", e)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
