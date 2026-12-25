"""YouTube Data API v3 via plain HTTPS (OAuth refresh token, resumable upload)."""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)
TOKEN_URL = "https://oauth2.googleapis.com/token"
SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/youtube.force-ssl",
          "https://www.googleapis.com/auth/yt-analytics.readonly"]   # watch-time learning


def access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    r = requests.post(TOKEN_URL, data={"client_id": client_id, "client_secret": client_secret,
                                       "refresh_token": refresh_token,
                                       "grant_type": "refresh_token"}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"YouTube token refresh failed {r.status_code}: {r.text[:300]} "
                           "(if this says invalid_grant, re-run tools/youtube_auth.py and make "
                           "sure the OAuth app is set to 'In production', not 'Testing')")
    return r.json()["access_token"]


def clean_tags(tags: list[str]) -> list[str]:
    """YouTube rejects the WHOLE upload for one bad tag ("invalidTags"): no < > , quotes or #,
    each tag <= 30 chars, and <= 500 chars in total (a tag with spaces counts its quotes)."""
    import re as _re
    out, total, seen = [], 0, set()
    for t in tags or []:
        t = _re.sub(r'[<>,"#\n\r\t]', " ", str(t))
        t = _re.sub(r"\s+", " ", t).strip()[:30].strip()
        if len(t) < 2 or t.lower() in seen:
            continue
        cost = len(t) + (2 if " " in t else 0) + (1 if out else 0)
        if total + cost > 480:
            break
        out.append(t); seen.add(t.lower()); total += cost
    return out


def upload(token: str, path: Path, title: str, description: str, tags: list[str],
           category_id: str, privacy: str, made_for_kids: bool,
           synthetic: bool, language: str = "en") -> dict:
    meta = {
        "snippet": {"title": title[:100], "description": description[:4900],
                    "tags": clean_tags(tags), "categoryId": category_id,
                    "defaultLanguage": language, "defaultAudioLanguage": language},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": made_for_kids,
                   "containsSyntheticMedia": synthetic, "embeddable": True},
    }
    size = os.path.getsize(path)
    init = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos",
        params={"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "true"},
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
        data=json.dumps(meta), timeout=60)
    if init.status_code >= 400:
        raise RuntimeError(f"YouTube upload init {init.status_code}: {init.text[:400]}")
    location = init.headers["Location"]
    for attempt in range(5):
        try:
            with open(path, "rb") as f:
                r = requests.put(location, data=f, timeout=1800,
                                 headers={"Content-Type": "video/mp4",
                                          "Content-Length": str(size)})
            if r.status_code in (200, 201):
                v = r.json()
                return {"id": v["id"], "url": f"https://www.youtube.com/watch?v={v['id']}",
                        "privacy": v.get("status", {}).get("privacyStatus")}
            if r.status_code < 500:
                raise RuntimeError(f"YouTube upload {r.status_code}: {r.text[:400]}")
        except requests.RequestException as e:
            log.warning("upload attempt %d failed: %s", attempt + 1, e)
        time.sleep(2 ** attempt * 5)
    raise RuntimeError("YouTube upload failed after retries")


def set_thumbnail(token: str, video_id: str, image: Path) -> None:
    with open(image, "rb") as f:
        r = requests.post("https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                          params={"videoId": video_id},
                          headers={"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"},
                          data=f, timeout=120)
    if r.status_code >= 400:
        log.warning("thumbnail not set (%s): %s — custom thumbnails need a phone-verified channel",
                    r.status_code, r.text[:200])


def stats(token: str, video_ids: list[str]) -> dict[str, dict]:
    out = {}
    for i in range(0, len(video_ids), 50):
        r = requests.get("https://www.googleapis.com/youtube/v3/videos",
                         params={"part": "statistics,status", "id": ",".join(video_ids[i:i+50])},
                         headers={"Authorization": f"Bearer {token}"}, timeout=30)
        r.raise_for_status()
        for v in r.json().get("items", []):
            s = v.get("statistics", {})
            out[v["id"]] = {"views": int(s.get("viewCount", 0)), "likes": int(s.get("likeCount", 0)),
                            "comments": int(s.get("commentCount", 0)),
                            "privacy": v.get("status", {}).get("privacyStatus")}
    return out


def comment(token: str, video_id: str, text: str) -> None:
    """Post the first comment (a question to spark discussion). Pin it in Studio if you like."""
    r = requests.post("https://www.googleapis.com/youtube/v3/commentThreads",
                      params={"part": "snippet"},
                      headers={"Authorization": f"Bearer {token}"},
                      json={"snippet": {"videoId": video_id, "topLevelComment": {
                          "snippet": {"textOriginal": text[:1000]}}}}, timeout=30)
    if r.status_code >= 400:
        log.warning("comment not posted (%s): %s", r.status_code, r.text[:200])


def add_to_playlist(token: str, title: str, video_id: str, cache_file: Path,
                    description: str = "") -> str | None:
    """File the video into a series playlist (created on first use). Playlists turn one view into
    a binge session and rank in YouTube search."""
    H = {"Authorization": f"Bearer {token}"}
    cache = {}
    try:
        cache = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    except Exception:  # noqa: BLE001
        cache = {}
    pid = cache.get(title)
    if not pid:
        r = requests.get("https://www.googleapis.com/youtube/v3/playlists", headers=H, timeout=30,
                         params={"part": "snippet", "mine": "true", "maxResults": 50})
        if r.status_code < 400:
            pid = next((p["id"] for p in r.json().get("items", [])
                        if p["snippet"]["title"].strip().lower() == title.strip().lower()), None)
        if not pid:
            r = requests.post("https://www.googleapis.com/youtube/v3/playlists", headers=H, timeout=30,
                              params={"part": "snippet,status"},
                              json={"snippet": {"title": title[:150], "description": description[:4900]},
                                    "status": {"privacyStatus": "public"}})
            if r.status_code >= 400:
                log.warning("playlist create failed (%s): %s", r.status_code, r.text[:200])
                return None
            pid = r.json()["id"]
        cache[title] = pid
        cache_file.write_text(json.dumps(cache, indent=2, ensure_ascii=False))
    import time
    for wait in (0, 5, 15, 40):   # 409/5xx are common for a few seconds after an upload or a new playlist
        time.sleep(wait)
        r = requests.post("https://www.googleapis.com/youtube/v3/playlistItems", headers=H, timeout=30,
                          params={"part": "snippet"},
                          json={"snippet": {"playlistId": pid,
                                            "resourceId": {"kind": "youtube#video", "videoId": video_id}}})
        if r.status_code not in (409, 500, 503):
            break
    if r.status_code >= 400:
        log.warning("playlist add failed (%s): %s", r.status_code, r.text[:200])
        return None
    return pid
