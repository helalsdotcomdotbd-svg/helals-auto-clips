"""Read-only: print the public contact email and website each page shows."""
import requests
from publish import page_ids, page_token, FB_API

for n, page in enumerate(page_ids(), 1):
    tok = page_token({}, page)
    r = requests.get(f"{FB_API}/{page}", params={"fields": "emails,website", "access_token": tok}, timeout=60).json()
    print("page", n, "public email:", r.get("emails"), "| error:", (r.get("error") or {}).get("code"))
