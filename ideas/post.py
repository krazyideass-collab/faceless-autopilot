"""One AI automation idea a day, as an Instagram carousel on @theironagora (owner's choice, 25 Dec 2026).

The slides and captions are made in the hisaab-tools repo and listed at https://hisaabtools.in/ig/posts.json.
Uses the same Instagram key as the reels engines. State: data/ai_ideas.json. Run: python -m ideas.post [--dry]
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sys
import time
from pathlib import Path

import requests

ACCOUNT, SITE = "theironagora", "https://hisaabtools.in/ig"
STATE = Path(__file__).resolve().parent.parent / "data" / "ai_ideas.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def pick(posts: list[dict], state: dict, today: dt.date) -> dict | None:
    """The oldest unposted idea from the last 4 days, unless one already went out today."""
    if any(v.get("date") == today.isoformat() for v in state.values()):
        return None
    ok = [p for p in posts if re.fullmatch(r"[a-z0-9-]{3,60}", p["slug"]) and p["slug"] not in state and 2 <= p["slides"] <= 10
          and today - dt.timedelta(days=3) <= dt.date.fromisoformat(p["date"]) <= today]
    return min(ok, key=lambda p: p["date"]) if ok else None


def publish(ig, post: dict, http=requests, wait=time.sleep) -> dict:
    def ask(path, **f):
        return ig._check(http.get(f"{ig.base}/{path}", params={**f, "access_token": ig.token}, timeout=30), path)

    def make(path="media", **d):
        return ig._check(http.post(f"{ig.base}/{ig.uid}/{path}", data={**d, "access_token": ig.token}, timeout=90), path)["id"]

    def done(i):
        for _ in range(24):
            s = ask(i, fields="status_code").get("status_code")
            if s == "FINISHED":
                return i
            if s in ("ERROR", "EXPIRED"):
                raise RuntimeError("Instagram couldn't process a slide")
            wait(5)
        raise RuntimeError("Instagram took too long")

    first = post["caption"].split("\n")[0]   # already up? (the last run may have posted but failed to save that)
    for m in ask(f"{ig.uid}/media", fields="id,caption,permalink", limit=50).get("data", []):
        if (m.get("caption") or "").split("\n")[0] == first:
            return {"id": m["id"], "url": m.get("permalink", "")}
    kids = [done(make(image_url=f"{SITE}/{post['slug']}/{n}.jpg", is_carousel_item="true")) for n in range(1, post["slides"] + 1)]
    mid = make("media_publish", creation_id=done(make(media_type="CAROUSEL", children=",".join(kids), caption=post["caption"][:2200])))
    try:
        url = ask(mid, fields="permalink").get("permalink", "")
    except Exception:  # noqa: BLE001  (it is posted; only the link is missing)
        url = ""
    return {"id": mid, "url": url}


def main(dry: bool) -> None:
    logging.basicConfig(level=logging.WARNING)
    from autopilot.instagram import IG
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    r = requests.get(f"{SITE}/posts.json", timeout=30)
    r.raise_for_status()
    today = dt.datetime.now(IST).date()
    ig = IG(os.environ["IG_USER_ID"].strip(), os.environ["IG_ACCESS_TOKEN"].strip())   # the saved key has stray whitespace
    name = ig._check(requests.get(f"{ig.base}/{ig.uid}", params={"fields": "username", "access_token": ig.token}, timeout=30), "account")["username"]
    if name != ACCOUNT:
        raise SystemExit(f"The key belongs to @{name}, not @{ACCOUNT}. Nothing posted.")
    if dry:
        for p in r.json():
            for n in range(1, p["slides"] + 1):
                h = requests.head(f"{SITE}/{p['slug']}/{n}.jpg", timeout=30)
                assert h.status_code == 200 and h.headers["content-type"] == "image/jpeg", (p["slug"], n, h.status_code)
        print(f"Dry run: signed in as @{name}. Waiting: {[(p['slug'], p['date']) for p in r.json() if p['slug'] not in state]}. All slides load. Nothing posted.")
        return
    post = pick(r.json(), state, today)
    if not post:
        print("Nothing to post today.")
        return
    out = publish(ig, post)
    state[post["slug"]] = {**out, "date": today.isoformat()}
    STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n")
    print("Posted", post["slug"], out["url"])


if __name__ == "__main__":
    main("--dry" in sys.argv)
