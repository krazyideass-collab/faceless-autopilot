"""Audience analyser: what OUR viewers say and do, summarised for the scout and the writers.

Weekly, per language: recent YouTube comments (each channel), recent Instagram Reel comments and
our own watch-time data are read by the AI, which writes down what viewers love, what bores them,
what they correct us on and which topics they ask for. Saved to data/research/audience-<lang>.json.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import requests

log = logging.getLogger(__name__)
YT = "https://www.googleapis.com/youtube/v3"


def yt_comments(token: str, n_videos: int = 25, per_video: int = 20) -> list[str]:
    H = {"Authorization": f"Bearer {token}"}
    ch = requests.get(f"{YT}/channels", headers=H, timeout=30, params={"part": "id,contentDetails", "mine": "true"}).json()
    items = ch.get("items") or []
    if not items:
        return []
    cid = items[0]["id"]
    out, page = [], None
    for _ in range(3):
        r = requests.get(f"{YT}/commentThreads", headers=H, timeout=30, params={
            "part": "snippet", "allThreadsRelatedToChannelId": cid, "maxResults": 100, "order": "time",
            "textFormat": "plainText", **({"pageToken": page} if page else {})})
        if r.status_code >= 400:
            break
        j = r.json()
        for t in j.get("items", []):
            s = t["snippet"]["topLevelComment"]["snippet"]
            if s.get("authorChannelId", {}).get("value") != cid:
                out.append(s.get("textDisplay", "")[:300])
        page = j.get("nextPageToken")
        if not page:
            break
    return out


def ig_comments(ig, limit_media: int = 25) -> list[str]:
    out = []
    try:
        r = requests.get(f"{ig.base}/{ig.uid}/media", timeout=30,
                         params={"fields": "id", "limit": limit_media, "access_token": ig.token}).json()
        for m in r.get("data", []):
            c = requests.get(f"{ig.base}/{m['id']}/comments", timeout=30,
                             params={"fields": "text,username", "limit": 50, "access_token": ig.token}).json()
            out += [x.get("text", "")[:300] for x in c.get("data", []) if x.get("username") != "theironagora"]
    except Exception as e:  # noqa: BLE001
        log.warning("audience: IG comments failed: %s", e)
    return out


ANALYSE = """You analyse the audience of a faceless facts/stories channel ({lang}).
Below are viewers' recent comments and our watch-time data. Return JSON only:
{{"summary": "4-6 sentences: what they love, what bores them, how they talk, what makes them comment",
  "loves": ["up to 8 specific things"], "dislikes": ["up to 6"],
  "corrections": ["facts viewers said we got wrong, if any"],
  "asks": ["topics or questions viewers asked us to cover, up to 10"],
  "best_hooks": ["opening styles that held viewers longest, from the watch data"]}}
Be specific and only state what the data shows.

WATCH DATA (best and worst held videos):
{retention}

COMMENTS ({n}):
{comments}"""


def analyse(ctx, lang: str) -> dict:
    cfg = ctx.cfg
    comments = []
    try:
        tok = ctx.yt_token()
        if tok:
            comments += yt_comments(tok)
    except Exception as e:  # noqa: BLE001
        log.warning("audience: YouTube comments failed: %s", e)
    ig = ctx.ig()
    if ig:
        comments += ig_comments(ig)
    eng = "hindi" if lang == "hi" else "english"
    rp = Path(cfg.paths.data_dir) / "research" / f"retention-{eng}.json"
    ret = json.loads(rp.read_text()) if rp.exists() else []
    retention = "\n".join(f"- {r['score']:.0f}% watched: {r['title'][:70]} | opened: {r['hook'][:90]}"
                          for r in (ret[:6] + ret[-6:])) or "(none yet)"
    if len(comments) < 3 and not ret:
        log.info("audience (%s): not enough data yet", lang)
        return {}
    raw = ctx.llm().complete("You are a precise audience analyst. Answer with JSON only.",
                             ANALYSE.format(lang="Hindi/Hinglish" if lang == "hi" else "English",
                                            retention=retention, n=len(comments),
                                            comments="\n".join(f"- {c}" for c in comments[:400]) or "(none)"),
                             4000, 0.3)
    from .writer import _extract_json
    data = _extract_json(raw)
    data["n_comments"] = len(comments)
    out = Path(cfg.paths.data_dir) / "research" / f"audience-{lang}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    log.info("AUDIENCE %s (%d comments): %s", lang, len(comments), data.get("summary", "")[:300])
    return data
