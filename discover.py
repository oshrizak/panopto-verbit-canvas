"""discover.py — prints the tenant-specific values you need to finish your .env.

Run this AFTER you've set the *credentials* in .env:
    PANOPTO_SERVER, PANOPTO_CLIENT_ID, PANOPTO_CLIENT_SECRET,
    PANOPTO_USERNAME, PANOPTO_PASSWORD, CANVAS_BASE_URL, CANVAS_API_TOKEN

It then prints the remaining values to copy back into .env:
    VERBIT_PROVIDER_ID, REPLACEABLE_PROVIDER_IDS, PANOPTO_LTI_TOOL_ID,
    PANOPTO_USERS_FOLDER_ID, PANOPTO_PERSONAL_FOLDER_PREFIX, PANOPTO_CANVAS_PROVIDER

    python discover.py
"""
import requests

import config
from panopto_client import PanoptoClient

BACKSLASH = chr(92)


def main():
    pan = PanoptoClient()
    pan._get_token()  # verifies your Panopto credentials work

    print("\n" + "=" * 70)
    print("CAPTION PROVIDERS  ->  VERBIT_PROVIDER_ID + REPLACEABLE_PROVIDER_IDS")
    print("=" * 70)
    print("Copy the Id of your Verbit provider into VERBIT_PROVIDER_ID.")
    print("Copy the Id of 'Automatic Machine Captions' into REPLACEABLE_PROVIDER_IDS.\n")
    for p in pan.list_caption_providers():
        onoff = "ENABLED " if p.get("Enabled") else "disabled"
        print(f"  [{onoff}] {p.get('DisplayName')}")
        print(f"             Id = {p.get('Id')}")

    print("\n" + "=" * 70)
    print("CANVAS PANOPTO TOOL ID  ->  PANOPTO_LTI_TOOL_ID  (only for provisioner.py)")
    print("=" * 70)
    got_tool = False
    for acct in ("self", "1"):
        try:
            r = requests.get(
                f"{config.CANVAS_BASE_URL}/api/v1/accounts/{acct}/external_tools",
                headers={"Authorization": f"Bearer {config.CANVAS_API_TOKEN}"},
                params={"per_page": 100}, timeout=30)
        except requests.RequestException:
            continue
        if r.status_code == 200:
            tools = [t for t in r.json()
                     if "panopto" in (str(t.get("name", "")) + str(t.get("domain", ""))).lower()]
            for t in tools:
                print(f"  {t.get('name')}  ->  Id = {t['id']}  (domain {t.get('domain')})")
                got_tool = True
            if got_tool:
                break
    if not got_tool:
        print("  Not found via account 'self'/1. In Canvas: Admin > Settings > Apps,")
        print("  find Panopto and read its tool id from the URL/config.")

    print("\n" + "=" * 70)
    print("USERS FOLDER + PREFIX  ->  PANOPTO_USERS_FOLDER_ID / PANOPTO_PERSONAL_FOLDER_PREFIX")
    print("=" * 70)
    got_users = False
    try:
        r = pan.rest.get(
            f"https://{config.PANOPTO_SERVER}/Panopto/api/v1/folders/search",
            params={"searchQuery": "My Folder", "maxResults": 10}, timeout=30)
        for f in (r.json().get("Results") or []):
            d = pan.rest.get(
                f"https://{config.PANOPTO_SERVER}/Panopto/api/v1/folders/{f['Id']}",
                timeout=30).json()
            parent = d.get("ParentFolder") or {}
            name = d.get("Name", "")
            if parent.get("Name") == "Users" and BACKSLASH in name:
                prefix = name.split(BACKSLASH)[0] + BACKSLASH
                print(f"  PANOPTO_USERS_FOLDER_ID={parent.get('Id')}")
                print(f"  PANOPTO_PERSONAL_FOLDER_PREFIX={prefix}")
                print(f"  (detected from a personal folder named '{name}')")
                got_users = True
                break
    except requests.RequestException:
        pass
    if not got_users:
        print("  Couldn't auto-detect. In Panopto, open any user's 'My Recordings'")
        print("  folder: its parent is the 'Users' folder (id is in the URL), and the")
        print("  folder is named '<prefix>" + BACKSLASH + "<login_id>' — the prefix is")
        print("  your SSO membership provider (e.g. 'adfs" + BACKSLASH + "').")

    print("\n" + "=" * 70)
    print("PANOPTO_CANVAS_PROVIDER")
    print("=" * 70)
    print("  In Panopto: System > Identity Providers > your Canvas provider's")
    print("  'Instance Name' (commonly 'canvasprod').\n")


if __name__ == "__main__":
    main()
