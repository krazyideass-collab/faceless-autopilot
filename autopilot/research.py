"""Competitor research: find what is winning RIGHT NOW on each platform in our niche, so the
writer can learn the angle/hook/title pattern and make an ORIGINAL video on a related topic.

- YouTube: search.list (most-viewed Shorts of the last N days for niche queries) + videos.list
  for real view/like/comment counts. Uses the channel's OAuth token (100 quota units/search).
- Instagram: Business Discovery API on a watch-list of public creator/business accounts in our
  niche (likes, comments, views of their recent Reels). Needs only the permissions we already
  have. Hashtag search would need Meta's "Instagram Public Content Access" review, so we don't.

Results are filtered through the sensitive-topic block and saved to data/research/ for the
weekly report.
"""
from __future__ import annotations

import json
import os
import logging
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .writer import sensitive_hit

log = logging.getLogger(__name__)
YT = "https://www.googleapis.com/youtube/v3"


def _score(views: int, likes: int, comments: int) -> float:
    return math.log1p(views) + 2.0 * math.log1p(likes) + 3.0 * math.log1p(comments)


def youtube_winners(token: str, queries: list[str], region: str = "IN", language: str = "en",
                    days: int = 14, per_query: int = 15, top: int = 8) -> list[dict]:
    H = {"Authorization": f"Bearer {token}"}
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids: dict[str, str] = {}
    for q in queries:
        r = requests.get(f"{YT}/search", headers=H, timeout=30, params={
            "part": "snippet", "q": q, "type": "video", "videoDuration": "short", "order": "viewCount",
            "publishedAfter": since, "regionCode": region, "relevanceLanguage": language,
            "maxResults": per_query, "safeSearch": "strict"})
        if r.status_code >= 400:
            log.warning("research: YouTube search '%s' failed (%s): %s", q, r.status_code, r.text[:160])
            continue
        for it in r.json().get("items", []):
            ids[it["id"]["videoId"]] = q
    if not ids:
        return []
    out = []
    keys = list(ids)
    for i in range(0, len(keys), 50):
        r = requests.get(f"{YT}/videos", headers=H, timeout=30, params={
            "part": "snippet,statistics,contentDetails", "id": ",".join(keys[i:i + 50])})
        if r.status_code >= 400:
            continue
        for v in r.json().get("items", []):
            sn, st = v["snippet"], v.get("statistics", {})
            title, desc = sn.get("title", ""), sn.get("description", "")[:300]
            if sensitive_hit(f"{title} {desc}", "trend"):
                continue
            hindi_script = any("\u0900" <= ch <= "\u097f" for ch in title)
            if language == "en" and hindi_script:
                continue          # English engine: skip Devanagari-titled videos
            views, likes, comments = (int(st.get(k, 0) or 0) for k in ("viewCount", "likeCount", "commentCount"))
            out.append({"platform": "youtube", "title": title, "text": desc, "views": views,
                        "likes": likes, "comments": comments, "creator": sn.get("channelTitle", ""),
                        "url": f"https://www.youtube.com/shorts/{v['id']}", "query": ids[v["id"]],
                        "score": _score(views, likes, comments)})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top]


def _shortcode(url: str) -> str:
    import re
    m = re.search(r"/(?:reel|p)/([A-Za-z0-9_-]+)", url or "")
    return m.group(1) if m else ""


def instagram_winners(ig_user_id: str, token: str, usernames: list[str], version: str = "v25.0",
                      days: int = 21, top: int = 8, refs: list[str] | None = None) -> list[dict]:
    """refs = Reel links the owner hand-picked; any found on a watched account is ranked first
    regardless of age (the API reads Reels only via their account's username)."""
    pinned = {_shortcode(u) for u in (refs or [])} - {""}
    base = f"https://graph.facebook.com/{version}/{ig_user_id}"
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for u in usernames:
        u = u.strip().lstrip("@")
        if not u:
            continue
        fields = (f"business_discovery.username({u}){{username,followers_count,media.limit(50)"
                  "{caption,like_count,comments_count,view_count,media_product_type,media_url,permalink,timestamp}}")
        r = requests.get(base, params={"fields": fields, "access_token": token}, timeout=30)
        if r.status_code >= 400:
            log.warning("research: Instagram @%s not readable (%s) — personal account or renamed?",
                        u, r.json().get("error", {}).get("message", "")[:100] if r.text else r.status_code)
            continue
        bd = r.json().get("business_discovery", {})
        followers = max(int(bd.get("followers_count") or 1), 1)
        for m in bd.get("media", {}).get("data", []):
            if m.get("media_product_type") != "REELS":
                continue
            is_ref = _shortcode(m.get("permalink", "")) in pinned
            try:
                if not is_ref and datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")) < since:
                    continue
            except Exception:  # noqa: BLE001
                pass
            cap = (m.get("caption") or "")[:400]
            if sensitive_hit(cap, "trend"):
                continue
            likes, comments, views = (int(m.get(k) or 0) for k in ("like_count", "comments_count", "view_count"))
            # relative to the account's size, so a small account's breakout counts too
            rel = (likes + 3 * comments) / followers
            out.append({"platform": "instagram", "title": cap.split("\n")[0][:120], "text": cap,
                        "views": views, "likes": likes, "comments": comments,
                        "creator": "@" + bd.get("username", u), "url": m.get("permalink", ""),
                        "video_url": m.get("media_url", ""),
                        "score": _score(views, likes, comments) + 4 * math.log1p(rel * 100)
                                 + (100 if is_ref else 0), "reference": is_ref})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top]


def gather(ctx, cfg) -> list[dict]:
    """Collect this engine's winners per config `research:`; never raises."""
    rc = dict(cfg.get("research") or {})
    found: list[dict] = []
    cached = Path(cfg.paths.data_dir) / "research" / f"{cfg.platform}-{datetime.now().strftime('%Y-%m-%d')}.json"
    if cached.exists() and os.environ.get("RESEARCH_REFRESH") != "1":
        try:                                     # research once a day per engine; reuse for later slots
            found = json.loads(cached.read_text())
            log.info("research: using today's cached winners (%d)", len(found))
            return found
        except Exception:  # noqa: BLE001
            found = []
    # owner's phone-shared references (Telegram inbox) join this engine's references + watch-list
    try:
        from .inbox import Inbox
        ib = Inbox("", cfg.paths.data_dir)
        urls, handles = ib.for_engine(cfg.platform)
        if urls or handles:
            rc["reference_reels"] = list(rc.get("reference_reels") or []) + [u for u in urls if "instagram" in u]
            rc["instagram_accounts"] = list(dict.fromkeys(handles + list(rc.get("instagram_accounts") or [])))
        yt_refs = [r for r in ib.refs if r["status"] == "ready" and "youtube" in r["url"]]
        for r in yt_refs:   # YouTube Shorts the owner shared: Gemini watches them directly
            found.append({"platform": "youtube", "title": "owner reference", "text": "", "views": 0,
                          "likes": 0, "comments": 0, "creator": "owner pick", "url": r["url"],
                          "score": 500.0, "reference": True})
    except Exception as e:  # noqa: BLE001
        log.warning("research: inbox not loaded: %s", e)
    try:
        if rc.get("youtube_queries") and ctx.yt_token():
            found += youtube_winners(ctx.yt_token(), list(rc["youtube_queries"]),
                                     rc.get("region", "IN"), rc.get("language", "en"),
                                     int(rc.get("days", 14)))
    except Exception as e:  # noqa: BLE001
        log.warning("research: YouTube failed: %s", e)
    try:
        tok, uid = ctx.keys.get("IG_ACCESS_TOKEN"), ctx.keys.get("IG_USER_ID")
        if rc.get("instagram_accounts") and tok and uid:
            from .instagram import IG
            ig = IG(uid, tok, cfg.publish.graph_api_version)   # swaps in the Page token
            found += instagram_winners(uid, ig.token, list(rc["instagram_accounts"]),
                                       cfg.publish.graph_api_version, int(rc.get("days", 21)),
                                       refs=list(rc.get("reference_reels") or []))
    except Exception as e:  # noqa: BLE001
        log.warning("research: Instagram failed: %s", e)
    found.sort(key=lambda x: x["score"], reverse=True)
    # WATCH the top winners + any owner screen recordings, and grow the engine's playbook
    try:
        key = ctx.keys.get("GEMINI_API_KEY")
        if key and (found or rc.get("analyse_owner_recordings", True)):
            from . import intel
            tok, uid = ctx.keys.get("IG_ACCESS_TOKEN"), ctx.keys.get("IG_USER_ID")
            analyses = intel.analyse(cfg, key, found, tok, uid, int(rc.get("analyse_top", 3))) if found else []
            analyses += intel.analyse_owner_recordings(
                cfg, key, Path("assets/references"), Path(cfg.paths.data_dir) / "research" / "owner-refs-seen.json")
            intel.update_playbook(cfg, key, analyses)
    except Exception as e:  # noqa: BLE001
        log.warning("research: video analysis failed: %s", e)
    if found:
        d = Path(cfg.paths.data_dir) / "research"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{cfg.platform}-{datetime.now().strftime('%Y-%m-%d')}.json").write_text(
            json.dumps(found, indent=2, ensure_ascii=False))
        log.info("research: %d winners, top: %s", len(found),
                 " | ".join(f"{w['title'][:50]} ({w['views'] or w['likes']})" for w in found[:3]))
    return found


def is_research_day(cfg, tz: str = "Asia/Kolkata") -> bool:
    from zoneinfo import ZoneInfo
    days = [d[:3].lower() for d in ((cfg.get("research") or {}).get("weekdays") or [])]
    return datetime.now(ZoneInfo(tz)).strftime("%a").lower() in days
