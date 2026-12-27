"""Owner approval before anything goes live.

Videos of the kinds listed in config `approval.kinds` are uploaded to YouTube as UNLISTED
(only people with the link can see them). The owner gets the link on Telegram
(@IronAgoraYT_bot) and replies:
    approve v101   -> the video is made public
    reject v101    -> the video is made private (never shown); the owner can delete it later
Replies are picked up every ~20 minutes by the "Approvals" workflow.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import requests

log = logging.getLogger("autopilot")


def _file(data_dir: str) -> Path:
    return Path(data_dir) / "approvals.json"


def load(data_dir: str) -> list[dict]:
    try:
        return json.loads(_file(data_dir).read_text())
    except Exception:  # noqa: BLE001
        return []


def save(data_dir: str, items: list[dict]) -> None:
    _file(data_dir).write_text(json.dumps(items, indent=1, ensure_ascii=False))


def add(data_dir: str, post_id: int, platform: str, yt_id: str, title: str, kind: str) -> None:
    items = [i for i in load(data_dir) if i["post_id"] != post_id or i["platform"] != platform]
    items.append({"post_id": post_id, "platform": platform, "yt_id": yt_id, "title": title, "kind": kind,
                  "status": "waiting", "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    save(data_dir, items)


def record_decision(data_dir: str, post_id: int, approve: bool) -> str:
    items = load(data_dir)
    if any(i["post_id"] == post_id and i["status"] in ("published", "rejected", "approve", "reject") for i in items):
        return ""                      # already handled by the approvals watcher
    hit = [i for i in items if i["post_id"] == post_id and i["status"] == "waiting"]
    if not hit:
        return f"No video v{post_id} is waiting for approval."
    for i in hit:
        i["status"] = "approve" if approve else "reject"
    save(data_dir, items)
    return (f"✅ v{post_id} approved — it goes public within ~20 minutes." if approve else
            f"🗑 v{post_id} rejected — it will be set to private (not shown to anyone).")


def set_privacy(token: str, yt_id: str, privacy: str) -> bool:
    H = {"Authorization": f"Bearer {token}"}
    r = requests.get("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=30,
                     params={"part": "status", "id": yt_id})
    items = r.json().get("items", []) if r.ok else []
    if not items:
        log.warning("approval: video %s not found", yt_id)
        return False
    status = items[0]["status"]
    body = {"id": yt_id, "status": {"privacyStatus": privacy,
                                    "selfDeclaredMadeForKids": status.get("selfDeclaredMadeForKids", False),
                                    "embeddable": status.get("embeddable", True),
                                    "license": status.get("license", "youtube")}}
    r = requests.put("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=30,
                     params={"part": "status"}, json=body)
    if r.status_code >= 400:
        log.warning("approval: privacy change failed %s %s", r.status_code, r.text[:200])
        return False
    return True


DECISION_RE = __import__("re").compile(r"^\s*(approve|reject|yes|no|ok|post|drop)\s*v\s*#?(\d+)\s*\W*$", 2)


def peek_decisions(token: str, owner: int | None) -> list[tuple[int, int, bool]]:
    """Read (without consuming) the bot's pending messages; returns (update_id, post_id, approve).
    Not consuming keeps the main inbox (references) intact: it reads the same messages later."""
    try:
        r = requests.get(f"https://api.telegram.org/bot{token}/getUpdates", params={"timeout": 0}, timeout=40)
        ups = r.json().get("result", []) if r.ok else []
    except Exception as e:  # noqa: BLE001
        log.warning("approvals: Telegram read failed: %s", e)
        return []
    out = []
    for u in ups:
        msg = u.get("message") or {}
        if owner and msg.get("chat", {}).get("id") != owner:
            continue
        m = DECISION_RE.match((msg.get("text") or "").strip())
        if m:
            out.append((u["update_id"], int(m.group(2)), m.group(1).lower() in ("approve", "yes", "ok", "post")))
    return out
