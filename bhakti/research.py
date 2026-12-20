"""Daily trend research for Meldi Maa and Chamunda Maa reels — run SEPARATELY per deity.

1. Find what is winning now:
   - Instagram: Business Discovery API on a watch-list of big public Meldi / Chamunda pages
     (recent Reels with likes, comments, views, captions and the video file).
   - YouTube Shorts: most-viewed Shorts of the last 7 days for Gujarati queries.
2. WATCH the top 3 per deity with Gemini (it sees and hears the video) and learn why they win:
   hook, words, music, visuals, text style, comment/share triggers.
3. Merge the lessons into a rolling playbook per deity (data/bhakti/playbook-<deity>.json) that
   the writer reads for every reel.
4. Feed back our OWN reels' results (views, likes, shares, saves) so formats that work for this
   page get used more.
Nothing is downloaded for re-use: videos are only sent to Gemini for analysis.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone

import requests

from . import core

log = logging.getLogger("bhakti.research")
YT = "https://www.googleapis.com/youtube/v3"

BLOCK = ("politic", "election", "bjp", "congress", "murder", "accident", "news", "viral video of",
         "tantra", "black magic", "vashikaran")


def _score(views, likes, comments, rel=0.0):
    return math.log1p(views) + 2 * math.log1p(likes) + 3 * math.log1p(comments) + 4 * math.log1p(rel * 100)


def _ok(text: str) -> bool:
    t = (text or "").lower()
    return not any(b in t for b in BLOCK)


def instagram(cfg, deity: str, days: int = 10) -> list[dict]:
    ig = core.ig_for_research(cfg)
    if not ig:
        log.info("research: no Instagram token yet — skipping Instagram for %s", deity)
        return []
    since = datetime.now(timezone.utc) - timedelta(days=days)
    import re
    refs = core.read_json(core.data(cfg, "refs.json"), {"reels": [], "accounts": []})
    for r in core.read_json(core.data(cfg, "inbox/references.json"), []):   # shared to @BhaktiReelsInbox_bot
        if r.get("status") == "ready" and r.get("platform") == "instagram":
            refs["reels"].append(r["url"])
            if r.get("handle"):
                refs["accounts"].append(r["handle"])
    pinned = {m.group(1) for u in list(cfg.get("reference_reels") or []) + refs["reels"]
              for m in [re.search(r"/(?:reel|p)/([A-Za-z0-9_-]+)", u)] if m}
    accounts = list(cfg.deities[deity]["instagram_accounts"]) + [
        a for a in dict.fromkeys(list(cfg.get("reference_accounts") or []) + refs["accounts"])
        if a not in cfg.deities[deity]["instagram_accounts"]]
    out = []
    for u in accounts:
        fields = (f"business_discovery.username({u}){{username,followers_count,media.limit(40)"
                  "{caption,like_count,comments_count,view_count,media_product_type,media_url,permalink,timestamp}}")
        r = requests.get(f"{ig.base}/{ig.uid}", params={"fields": fields, "access_token": ig.token}, timeout=30)
        if r.status_code >= 400:
            log.info("research: @%s not readable (personal account or renamed)", u)
            continue
        bd = r.json().get("business_discovery", {})
        followers = max(int(bd.get("followers_count") or 1), 1)
        for m in bd.get("media", {}).get("data", []):
            if m.get("media_product_type") != "REELS":
                continue
            is_ref = any(f"/{c}" in (m.get("permalink") or "") for c in pinned)
            try:
                if not is_ref and datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")) < since:
                    continue
            except Exception:  # noqa: BLE001
                pass
            cap = (m.get("caption") or "")[:500]
            if not _ok(cap):
                continue
            likes, comments, views = (int(m.get(k) or 0) for k in ("like_count", "comments_count", "view_count"))
            out.append({"platform": "instagram", "deity": deity, "title": cap.split("\n")[0][:120], "text": cap,
                        "views": views, "likes": likes, "comments": comments, "creator": "@" + bd.get("username", u),
                        "url": m.get("permalink", ""), "video_url": m.get("media_url", ""),
                        "reference": is_ref,
                        "score": _score(views, likes, comments, (likes + 3 * comments) / followers)
                                 + (100 if is_ref else 0)})
    return out


def hashtags(cfg, deity: str, days: int = 14) -> list[dict]:
    """Top reels for the deity's hashtags via Instagram's official Hashtag Search
    (ig_hashtag_search → top_media). Uses a Facebook-login token (Iron Agora's or ours).
    Instagram allows 30 different hashtags per account per 7 days, so a few are used."""
    from autopilot.instagram import IG
    tags = cfg.deities[deity].get("research_hashtags") or []
    creds = [(core.env("IG_USER_ID"), core.env("IG_ACCESS_TOKEN"))]
    from .iglogin import is_ig_login_token
    if core.env("BK_IG_ACCESS_TOKEN") and not is_ig_login_token(core.env("BK_IG_ACCESS_TOKEN")):
        creds.insert(0, (cfg.instagram.get("user_id"), core.env("BK_IG_ACCESS_TOKEN")))
    since = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for uid, tok in creds:
        if not (uid and tok):
            continue
        base = f"https://graph.facebook.com/{cfg.instagram.graph_api_version}"
        ok = False
        for tag in tags:
            r = requests.get(f"{base}/ig_hashtag_search", timeout=30,
                             params={"user_id": uid, "q": tag.lstrip("#"), "access_token": tok})
            if r.status_code >= 400:
                log.info("research: hashtag #%s not available with this token: %s", tag, r.text[:160])
                break
            hid = (r.json().get("data") or [{}])[0].get("id")
            if not hid:
                continue
            for edge in ("top_media", "recent_media"):
                m = requests.get(f"{base}/{hid}/{edge}", timeout=30, params={
                    "user_id": uid, "limit": 50, "access_token": tok,
                    "fields": "caption,media_type,media_product_type,like_count,comments_count,permalink,timestamp,media_url"})
                if m.status_code >= 400:
                    log.info("research: #%s %s: %s", tag, edge, m.text[:160])
                    continue
                ok = True
                for it in m.json().get("data", []):
                    if it.get("media_type") != "VIDEO":
                        continue
                    try:
                        if datetime.fromisoformat(it["timestamp"].replace("+0000", "+00:00")) < since:
                            continue
                    except Exception:  # noqa: BLE001
                        pass
                    cap = (it.get("caption") or "")[:500]
                    if not _ok(cap):
                        continue
                    likes, comments = int(it.get("like_count") or 0), int(it.get("comments_count") or 0)
                    out.append({"platform": "instagram", "deity": deity, "title": cap.split("\n")[0][:120],
                                "text": cap, "views": 0, "likes": likes, "comments": comments,
                                "creator": f"#{tag.lstrip('#')}", "url": it.get("permalink", ""),
                                "video_url": it.get("media_url", ""), "via": edge,
                                "score": _score(0, likes, comments) + (1.0 if edge == "top_media" else 0)})
        if ok:
            break
    seen, uniq = set(), []
    for w in sorted(out, key=lambda x: -x["score"]):
        if w["url"] not in seen:
            seen.add(w["url"])
            uniq.append(w)
    log.info("research: hashtags %s → %d reels", deity, len(uniq))
    return uniq


def youtube(cfg, deity: str, days: int = 7) -> list[dict]:
    tok = core.yt_token()
    if not tok:
        return []
    H = {"Authorization": f"Bearer {tok}"}
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids: dict[str, str] = {}
    for q in cfg.deities[deity]["youtube_queries"]:
        r = requests.get(f"{YT}/search", headers=H, timeout=30, params={
            "part": "snippet", "q": q, "type": "video", "videoDuration": "short", "order": "viewCount",
            "publishedAfter": since, "regionCode": "IN", "relevanceLanguage": "gu", "maxResults": 12})
        if r.status_code >= 400:
            log.warning("research: YouTube '%s' %s", q, r.status_code)
            continue
        for it in r.json().get("items", []):
            ids[it["id"]["videoId"]] = q
    out = []
    keys = list(ids)
    for i in range(0, len(keys), 50):
        r = requests.get(f"{YT}/videos", headers=H, timeout=30,
                         params={"part": "snippet,statistics", "id": ",".join(keys[i:i + 50])})
        if r.status_code >= 400:
            continue
        for v in r.json().get("items", []):
            sn, st = v["snippet"], v.get("statistics", {})
            text = f"{sn.get('title', '')}\n{sn.get('description', '')[:300]}"
            if not _ok(text):
                continue
            views, likes, comments = (int(st.get(k, 0) or 0) for k in ("viewCount", "likeCount", "commentCount"))
            out.append({"platform": "youtube", "deity": deity, "title": sn.get("title", ""), "text": text,
                        "views": views, "likes": likes, "comments": comments, "creator": sn.get("channelTitle", ""),
                        "url": f"https://www.youtube.com/shorts/{v['id']}", "score": _score(views, likes, comments)})
    return out


ANALYSE = """You are a top Instagram strategist for GUJARATI DEVOTIONAL reels about {deity}.
Watch this {platform} reel (views {views}, likes {likes}, comments {comments}) and explain exactly
WHY it performs. Return JSON only:
{{
  "format": "darshan / shayari / katha / bhajan clip / blessing / emotional / other",
  "hook": "first 1-2 seconds: what is shown/said and why it stops the scroll",
  "gujarati_lines": "style of the words (do NOT copy them): length, rhyme, pride/emotion, Kathiyawadi words",
  "voice_and_music": "voice type, singing or speaking, music style, tempo, dhol/garba/aarti feel",
  "visuals": "imagery, colours, text font/size/position, transitions, effects, cover frame",
  "engagement": ["comment prompts like 'Jay Maa lakho', tag/share triggers, save triggers"],
  "duration_seconds": 0,
  "copy_this": ["3-5 reusable techniques"],
  "avoid": ["weak or risky parts, chain-letter threats, copyright music, etc."]
}}"""

MERGE = """Merge these analyses of top-performing {deity} reels into ONE compact playbook for an
ORIGINAL Gujarati devotional Instagram page (animated devotional art + Gujarati voice + on-screen
Gujarati text + own instrumental music). Keep techniques that repeat or are clearly powerful.
Drop anything manipulative (chain-letter threats, fake miracles) or copyright-dependent.
Return JSON only:
{{"formats_that_win": ["..."], "hooks": ["..."], "line_style": ["..."], "voice_music": ["..."],
  "visual_rules": ["..."], "engagement": ["..."], "best_length_seconds": 0, "avoid": ["..."]}}
Max 6 short items per list.

PREVIOUS PLAYBOOK:
{previous}

NEW ANALYSES:
{analyses}"""


def learn(cfg, deity: str, winners: list[dict], top: int = 3) -> dict:
    from autopilot import intel
    key = core.env("GEMINI_API_KEY")
    pb_file = core.data(cfg, f"playbook-{deity}.json")
    previous = core.read_json(pb_file, {})
    if not key or not winners:
        return previous
    models = [cfg.llm.gemini_model] + list(cfg.llm.gemini_fallback_models)
    ig = core.ig_for_research(cfg)
    name = cfg.deities[deity]["name_en"]
    analyses = []
    ranked = sorted(winners, key=lambda x: -x["score"])
    ig = [w for w in ranked if w["platform"] == "instagram"]
    pick = ig[:2] + [w for w in ranked if w not in ig[:2]][: top - len(ig[:2])]   # Instagram first
    for w in pick:
        part = intel._video_part(w, ig.token if ig else None, ig.uid if ig else None, cfg.instagram.graph_api_version)
        prompt = ANALYSE.format(deity=name, platform=w["platform"], views=w["views"], likes=w["likes"],
                                comments=w["comments"])
        parts = ([part] if part else []) + [{"text": prompt + ("" if part else f"\n\n(Caption only:)\n{w['text'][:1200]}")}]
        a = intel._gemini(key, models, parts)
        if a:
            a["source"] = {k: w[k] for k in ("platform", "creator", "url", "views", "likes", "comments")}
            a["watched"] = bool(part)
            analyses.append(a)
            log.info("research: learned from %s (%s)", w["url"], "watched" if part else "caption")
    if not analyses:
        return previous
    with core.data(cfg, f"analyses-{deity}.jsonl").open("a", encoding="utf-8") as fh:
        import json
        for a in analyses:
            fh.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), **a}, ensure_ascii=False) + "\n")
    import json
    merged = intel._gemini(key, models, [{"text": MERGE.format(
        deity=name, previous=json.dumps({k: v for k, v in previous.items() if k not in ("updated", "based_on")},
                                        ensure_ascii=False),
        analyses=json.dumps(analyses, ensure_ascii=False)[:30000])}])
    if merged:
        merged["updated"] = datetime.now().isoformat(timespec="seconds")
        merged["based_on"] = previous.get("based_on", 0) + len(analyses)
        core.write_json(pb_file, merged)
        return merged
    return previous


def _merge(cfg, deity: str, analyses: list[dict]) -> bool:
    import json
    from autopilot import intel
    key = core.env("GEMINI_API_KEY")
    pb_file = core.data(cfg, f"playbook-{deity}.json")
    previous = core.read_json(pb_file, {})
    models = [cfg.llm.gemini_model] + list(cfg.llm.gemini_fallback_models)
    merged = intel._gemini(key, models, [{"text": MERGE.format(
        deity=cfg.deities[deity]["name_en"],
        previous=json.dumps({k: v for k, v in previous.items() if k not in ("updated", "based_on")}, ensure_ascii=False),
        analyses=json.dumps(analyses, ensure_ascii=False)[:30000])}])
    if not merged:
        return False
    merged["updated"] = datetime.now().isoformat(timespec="seconds")
    merged["based_on"] = previous.get("based_on", 0) + len(analyses)
    core.write_json(pb_file, merged)
    return True


def learn_from_video(cfg, deity: str, data: bytes, note: str = "") -> bool:
    """A screen recording the owner sent: watched by Gemini and weighted as an owner pick."""
    import base64
    import json
    from autopilot import intel
    key = core.env("GEMINI_API_KEY")
    if not key or not data:
        return False
    models = [cfg.llm.gemini_model] + list(cfg.llm.gemini_fallback_models)
    prompt = ANALYSE.format(deity=cfg.deities[deity]["name_en"], platform="Instagram (OWNER'S PICK — the page "
                            "owner loves this one, weight it strongly)", views="many", likes="many", comments="many")
    if note.strip():
        prompt += f"\n\nOwner's note about why they like it: {note[:400]}"
    a = intel._gemini(key, models, [{"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(data).decode()}},
                                    {"text": prompt}])
    if not a:
        return False
    a["source"] = {"platform": "owner_reference", "note": note[:200]}
    a["watched"] = True
    with core.data(cfg, f"analyses-{deity}.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), **a}, ensure_ascii=False) + "\n")
    return _merge(cfg, deity, [a])


def own_results(cfg) -> None:
    """Pull views/likes/shares/saves for our posted reels (first 7 days) into posts.json."""
    ig = core.ig_for_posting(cfg)
    if not ig:
        return
    posts_file = core.data(cfg, "posts.json")
    posts = core.read_json(posts_file, [])
    cutoff = datetime.now(timezone.utc) - timedelta(days=8)
    for p in posts:
        try:
            if datetime.fromisoformat(p["posted_at"]) < cutoff:
                continue
        except Exception:  # noqa: BLE001
            continue
        stats = ig.insights(p["media_id"])
        if stats:
            p["stats"] = stats
    core.write_json(posts_file, posts)


def run(cfg, deity: str) -> list[dict]:
    found: list[dict] = []
    for fn in (hashtags, instagram, youtube):
        try:
            found += fn(cfg, deity)
        except Exception as e:  # noqa: BLE001
            log.warning("research: %s failed for %s: %s", fn.__name__, deity, e)
    found.sort(key=lambda x: -x["score"])
    day = core.now(cfg).strftime("%Y-%m-%d")
    core.write_json(core.data(cfg, f"research/{deity}-{day}.json"), found[:25])
    log.info("research %s: %d winners. Top: %s", deity, len(found),
             " | ".join(f"{w['title'][:40]} ({w['likes']} likes)" for w in found[:3]))
    try:
        learn(cfg, deity, found)
    except Exception as e:  # noqa: BLE001
        log.warning("research: learning failed for %s: %s", deity, e)
    return found[:10]
