"""Post a finished, owner-approved video (made outside this repo) to YouTube, Instagram and Facebook.

Only the finished MP4 and its text come here, on a short-lived branch `ready/<id>` holding
video.mp4 + post.json. Nothing is rendered or edited. Safety:
  - the run must name the first 12+ characters of the video's SHA-256, so the file that was
    approved is the only file that can be posted
  - the same id never posts twice; after a partial failure a re-run posts only what is missing
  - the post is recorded under the Hindi (or English) engine, so it takes one of that day's
    planned slots instead of adding an extra post
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)
ID = re.compile(r"^[a-z0-9][a-z0-9-]{2,60}$")
MAX_SECONDS = 90
PLATFORMS = (("youtube", "yt_id"), ("instagram", "ig_id"), ("facebook", "fb_id"))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def probe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                        "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
                       capture_output=True, text=True, check=True)
    d = json.loads(r.stdout)
    v = next((s for s in d["streams"] if s["codec_type"] == "video"), None)
    if not v:
        raise ValueError("no picture in the video file")
    return {"seconds": float(d["format"]["duration"]), "w": v["width"], "h": v["height"],
            "audio": any(s["codec_type"] == "audio" for s in d["streams"])}


def load(folder: Path, rid: str, approved_sha: str) -> tuple[Path, dict, dict]:
    """Return (video, post, facts) or raise ValueError saying exactly what is wrong."""
    if not ID.match(rid):
        raise ValueError(f"bad id {rid!r}")
    video, meta = folder / "video.mp4", folder / "post.json"
    if not video.exists() or not meta.exists():
        raise ValueError("video.mp4 or post.json is missing")
    approved_sha = approved_sha.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{12,64}", approved_sha):
        raise ValueError("the approved fingerprint must be 12-64 hex characters")
    if not sha256(video).startswith(approved_sha):
        raise ValueError("this is not the video that was approved (fingerprint differs)")
    post = json.loads(meta.read_text(encoding="utf-8"))
    for k in ("title", "description", "ig_caption", "topic"):
        if not str(post.get(k) or "").strip():
            raise ValueError(f"post.json: {k} is empty")
    if len(post["title"]) > 100:
        raise ValueError("title is over YouTube's 100 characters")
    if len(post["ig_caption"]) > 2200:
        raise ValueError("Instagram caption is over 2,200 characters")
    if len(re.findall(r"#\w+", post["ig_caption"])) > 5:
        raise ValueError("Instagram allows 5 hashtags at most")
    f = probe(video)
    if not f["audio"]:
        raise ValueError("the video has no sound")
    if not 3 <= f["seconds"] <= MAX_SECONDS:
        raise ValueError(f"video is {f['seconds']:.0f}s, outside 3-{MAX_SECONDS}s")
    if abs(f["w"] / f["h"] - 9 / 16) > 0.01:
        raise ValueError(f"video is {f['w']}x{f['h']}, not 9:16")
    return video, post, f


def missing(row) -> list[str]:
    return [p for p, col in PLATFORMS if not (row and row[col])]


def wanted(post: dict) -> list[str]:
    """Platforms this reel goes to. post.json may name them, e.g. when Instagram is posted elsewhere."""
    names = [p for p, _ in PLATFORMS]
    chosen = post.get("platforms") or names
    bad = [p for p in chosen if p not in names]
    if bad:
        raise ValueError(f"post.json: unknown platforms {bad}")
    return chosen


def due(queue: list[dict], posted: set[str], now) -> dict | None:
    """The approved reel whose time has come today and is not fully posted yet (one per run)."""
    from datetime import datetime
    for item in sorted(queue, key=lambda x: x["at"]):
        at = datetime.fromisoformat(item["at"])
        if at <= now and at.date() == now.astimezone(at.tzinfo).date() and f"ready/{item['id']}" not in posted:
            return item
    return None
