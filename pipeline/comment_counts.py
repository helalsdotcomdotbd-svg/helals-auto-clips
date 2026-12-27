"""Read-only: how many viewers answered the closing question of an own video. Prints counts only, never names or texts."""
import sys

import requests

import insights as ins
import publish as pub
from drive import Drive


def main(video, answer):
    _, state = Drive().read_state()
    page = pub.page_ids()[0]
    tok = pub.page_token(state, page)
    r = requests.get(f"{ins.FB_API}/{video}/comments", timeout=60, params={
        "fields": "message,from{id}", "filter": "stream", "limit": 100, "access_token": tok})
    if not r.ok:
        print("COMMENTS status", r.status_code)
        return
    rows = r.json().get("data", [])
    own = [c for c in rows if str(c.get("from", {}).get("id")) == str(page)]
    others = [c for c in rows if c not in own]
    text = [c.get("message", "").lower() for c in others]
    print("COMMENTS total", len(rows), "page itself", len(own), "viewers", len(others),
          "with the answer", sum(answer in t for t in text), "with a question mark", sum("?" in t for t in text),
          "sender hidden", sum("from" not in c for c in rows))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2].lower())
