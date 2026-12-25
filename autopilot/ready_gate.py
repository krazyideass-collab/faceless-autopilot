"""Decide which finished reel a run of ready.yml should post; prints GitHub step outputs.

Standard library only, so it runs before anything is installed.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

from .ready import ID, due

SHA = re.compile(r"^[0-9a-f]{12,64}$")


def pick(now: datetime, data: Path = Path("data")) -> dict | None:
    if os.environ.get("EVENT") != "schedule":
        return {"id": os.environ.get("IN_ID", ""), "sha": os.environ.get("IN_SHA", "").strip().lower(),
                "platform": os.environ.get("IN_PLATFORM") or "hindi",
                "dry": "false" if os.environ.get("IN_DRY") == "false" else "true"}
    q = data / "ready_queue.json"
    if not q.exists():
        return None
    db = sqlite3.connect(data / "tracker.db")
    posted = {r[0] for r in db.execute(
        "SELECT video_file FROM posts WHERE status='posted' AND video_file LIKE 'ready/%'")}
    item = due(json.loads(q.read_text(encoding="utf-8")), posted, now)
    return item and {"id": item["id"], "sha": item["sha"], "platform": item.get("platform", "hindi"), "dry": "false"}


def main() -> int:
    item = pick(datetime.now(timezone.utc))
    if not item:
        print("no reel is due", file=sys.stderr)
        return 0
    if not ID.match(item["id"]) or not SHA.match(item["sha"]) or item["platform"] not in ("hindi", "english"):
        print("bad id, fingerprint or platform", file=sys.stderr)
        return 1
    for k, v in item.items():
        print(f"{k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
