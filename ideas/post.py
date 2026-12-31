"""One AI automation idea a day, as an Instagram reel on @theironagora (owner's choice, 25 Dec 2026).

The reels and captions are made in the hisaab-tools repo and listed at https://hisaabtools.in/ig/posts.json.
Uses the same Instagram key as the reels engines. State: data/ai_ideas.json. Run: python -m ideas.post [--dry]
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sys
import tempfile
from pathlib import Path

import requests

ACCOUNT, SITE = "theironagora", "https://hisaabtools.in/ig"
STATE = Path(__file__).resolve().parent.parent / "data" / "ai_ideas.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def pick(posts: list[dict], state: dict, today: dt.date) -> dict | None:
    """The oldest unposted idea from the last 4 days, unless one already went out today.
    Only reels whose finished automation passed a real test (owner, 26 Dec 2026): "tested" is set by scripts/reel_gate.py in hisaab-tools.
    And only once the owner has said yes to selling it (same day): "on_sale" is the date of that yes."""
    if any(v.get("date") == today.isoformat() for v in state.values()):
        return None
    ok = [p for p in posts if re.fullmatch(r"[a-z0-9-]{3,60}", p["slug"]) and p["slug"] not in state and p.get("reel")
          and all(re.fullmatch(r"\d{4}-\d\d-\d\d", str(p.get(k) or "")) for k in ("tested", "on_sale")) and today - dt.timedelta(days=3) <= dt.date.fromisoformat(p["date"]) <= today]
    return min(ok, key=lambda p: p["date"]) if ok else None


def publish(ig, post: dict, http=requests) -> dict:
    def ask(path, **f):
        return ig._check(http.get(f"{ig.base}/{path}", params={**f, "access_token": ig.token}, timeout=30), path)

    first = post["caption"].split("\n")[0]   # already up? (the last run may have posted but failed to save that)
    for m in ask(f"{ig.uid}/media", fields="id,caption,permalink", limit=50).get("data", []):
        if (m.get("caption") or "").split("\n")[0] == first:
            return {"id": m["id"], "url": m.get("permalink", "")}
    r = http.get(f"{SITE}/{post['slug']}/reel.mp4", timeout=120)
    r.raise_for_status()
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "reel.mp4"
        f.write_bytes(r.content)
        out = ig.publish_reel(f, post["caption"])
    return {"id": out["id"], "url": out.get("url", "")}


def teaser(posts: list[dict], state: dict, slug: str) -> dict:
    """One named "Part 1" reel, posted once, only by hand and only with the owner's yes for it ("approved")."""
    p = next((p for p in posts if p["slug"] == slug and re.fullmatch(r"[a-z0-9-]{3,60}", slug)), None)
    if not p or not re.fullmatch(r"\d{4}-\d\d-\d\d", str(p.get("approved") or "")):
        raise SystemExit(f"{slug}: not listed, or not approved. Nothing posted.")
    if slug in state:
        raise SystemExit(f"{slug}: already posted, {state[slug]['url']}")
    return p


def main(dry: bool, name_it: str = "") -> None:
    logging.basicConfig(level=logging.WARNING)
    from autopilot.instagram import IG
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    r = requests.get(f"{SITE}/{'teasers' if name_it else 'posts'}.json", timeout=30)
    r.raise_for_status()
    today = dt.datetime.now(IST).date()
    ig = IG(os.environ["IG_USER_ID"].strip(), os.environ["IG_ACCESS_TOKEN"].strip())   # the saved key has stray whitespace
    name = ig._check(requests.get(f"{ig.base}/{ig.uid}", params={"fields": "username", "access_token": ig.token}, timeout=30), "account")["username"]
    if name != ACCOUNT:
        raise SystemExit(f"The key belongs to @{name}, not @{ACCOUNT}. Nothing posted.")
    if dry and not name_it:
        for p in r.json():
            if p.get("reel"):
                h = requests.head(f"{SITE}/{p['slug']}/reel.mp4", timeout=30)
                assert h.status_code == 200 and h.headers["content-type"] == "video/mp4", (p["slug"], h.status_code)
        print(f"Dry run: signed in as @{name}. Waiting: {[(p['slug'], p['date']) for p in r.json() if p.get('reel') and p['slug'] not in state]}. All reels load. Nothing posted.")
        return
    post = teaser(r.json(), state, name_it) if name_it else pick(r.json(), state, today)
    if not post:
        print("Nothing to post today.")
        return
    if dry:
        h = requests.head(f"{SITE}/{post['slug']}/reel.mp4", timeout=30)
        print("Dry run:", post["slug"], h.status_code, h.headers.get("content-type"), h.headers.get("content-length"), "\n" + post["caption"])
        return
    out = publish(ig, post)
    state[post["slug"]] = {**out, "date": today.isoformat()}
    STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False) + "\n")
    print("Posted", post["slug"], out["url"])


if __name__ == "__main__":
    main("--dry" in sys.argv, os.getenv("TEASER", "").strip())
