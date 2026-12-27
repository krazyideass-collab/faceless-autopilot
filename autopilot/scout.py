"""Topic scout for long videos: what people are watching RIGHT NOW in a category.

Before each long video it searches YouTube for the category's most-viewed long videos of the last
60 days (in the channel's language), scores them by views per subscriber (so a small channel's hit
counts more than a giant channel's normal upload), and hands the writer a "proven demand" list.
The writer picks a subject people are hungry for and tells it its own way - never a copy.
It also feeds in our own audience insights (audience.py) when they exist.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from .writer import sensitive_hit

log = logging.getLogger(__name__)
YT = "https://www.googleapis.com/youtube/v3"

QUERIES = {
    "mystery":   {"en": ["unsolved mystery documentary", "mysterious place explained"],
                  "hi": ["rahasya hindi documentary", "unsolved mystery hindi"]},
    "spy":       {"en": ["true spy story", "espionage operation story"],
                  "hi": ["jasoos ki kahani", "spy story hindi"]},
    "history":   {"en": ["history story documentary", "untold history"],
                  "hi": ["itihas ki kahani hindi", "history documentary hindi"]},
    "old_days":  {"en": ["how people lived 100 years ago", "daily life in the 1800s documentary"],
                  "hi": ["100 saal pehle log kaise", "purana zamana documentary hindi"]},
    "scary":     {"en": ["scary story animated", "horror story narration"],
                  "hi": ["darawani kahani", "horror story hindi"]},
    "games":     {"en": ["game review 2026", "new game review"],
                  "hi": ["game review hindi", "new game review hindi"]},
    "food":      {"en": ["history of food documentary", "how is it made food"],
                  "hi": ["khane ka itihas", "kaise banta hai factory hindi"]},
    "world":     {"en": ["incredible true story survival", "unbelievable true story"],
                  "hi": ["sachi ghatna hindi", "survival story hindi"]},
    "culture":   {"en": ["strange traditions around the world", "unique culture documentary"],
                  "hi": ["anokhi parampara duniya", "ajeeb riwaj hindi"]},
    "facts":     {"en": ["mind blowing facts documentary", "amazing facts long video"],
                  "hi": ["amazing facts hindi video", "rochak tathya hindi"]},
    "brands":    {"en": ["brand story how it became", "business case study story"],
                  "hi": ["brand ki kahani hindi", "business case study hindi"]},
    "heists":    {"en": ["biggest heist story", "famous con artist story"],
                  "hi": ["sabse badi chori kahani", "scam story hindi"]},
    "lost_places": {"en": ["abandoned places documentary", "lost city discovered"],
                    "hi": ["veeran jagah rahasya", "khoya hua shehar hindi"]},
    "disasters": {"en": ["engineering disaster explained", "why it collapsed documentary"],
                  "hi": ["haadsa kaise hua engineering", "disaster explained hindi"]},
    "space":     {"en": ["space mystery documentary", "universe mysteries explained"],
                  "hi": ["antariksh rahasya hindi", "space mystery hindi"]},
    "inventions": {"en": ["invention story history", "who invented it story"],
                   "hi": ["aavishkar ki kahani", "invention story hindi"]},
    "strange_laws": {"en": ["weirdest laws in the world", "strangest countries"],
                     "hi": ["duniya ke ajeeb kanoon", "ajeeb desh hindi"]},
}


def demand(token: str, category: str, lang: str, extra_queries: list[str] | None = None,
           days: int = 60, top: int = 8) -> list[dict]:
    qs = (QUERIES.get(category, {}).get(lang) or []) + list(extra_queries or [])
    if not token or not qs:
        return []
    H = {"Authorization": f"Bearer {token}"}
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ids = {}
    for q in qs[:3]:
        r = requests.get(f"{YT}/search", headers=H, timeout=30, params={
            "part": "snippet", "q": q, "type": "video", "videoDuration": "medium" if category == "games" else "long",
            "order": "viewCount", "publishedAfter": since, "regionCode": "IN" if lang == "hi" else "US",
            "relevanceLanguage": lang, "maxResults": 20, "safeSearch": "strict"})
        if r.status_code >= 400:
            log.warning("scout: search '%s' failed %s", q, r.status_code)
            continue
        for it in r.json().get("items", []):
            ids[it["id"]["videoId"]] = it["snippet"]["channelId"]
    if not ids:
        return []
    vids, chans = [], {}
    keys = list(ids)
    for i in range(0, len(keys), 50):
        r = requests.get(f"{YT}/videos", headers=H, timeout=30,
                         params={"part": "snippet,statistics", "id": ",".join(keys[i:i + 50])})
        vids += r.json().get("items", []) if r.status_code < 400 else []
    cids = list(set(ids.values()))
    for i in range(0, len(cids), 50):
        r = requests.get(f"{YT}/channels", headers=H, timeout=30,
                         params={"part": "statistics", "id": ",".join(cids[i:i + 50])})
        for c in (r.json().get("items", []) if r.status_code < 400 else []):
            chans[c["id"]] = int(c.get("statistics", {}).get("subscriberCount") or 0)
    out = []
    for v in vids:
        sn, st = v["snippet"], v.get("statistics", {})
        if sensitive_hit(sn.get("title", "") + " " + sn.get("description", "")[:200], "trend"):
            continue
        views = int(st.get("viewCount") or 0)
        subs = chans.get(sn["channelId"], 0)
        out.append({"title": sn["title"], "channel": sn["channelTitle"], "views": views, "subs": subs,
                    "score": views / max(subs, 2000)})
    out.sort(key=lambda x: x["score"], reverse=True)
    return out[:top]


def prompt_block(cfg, ctx_token: str | None, category: str) -> str:
    lang = "hi" if str(cfg.channel.get("language", "")).startswith(("hi", "hinglish")) else "en"
    lines = []
    try:
        hits = demand(ctx_token, category, lang)
        if hits:
            lines.append("PROVEN DEMAND - long videos in this category that viewers are watching right now "
                         "(views; 'outlier' = far more views than the channel's size):")
            lines += [f"- \"{h['title'][:110]}\" — {h['views']:,} views on a {h['subs']:,}-subscriber channel"
                      + (" (outlier)" if h["score"] > 3 else "") for h in hits]
            lines.append("Choose a subject with the same kind of pull, but a DIFFERENT story or angle. Never "
                         "copy a title, a structure or another creator's script.")
    except Exception as e:  # noqa: BLE001
        log.warning("scout failed: %s", e)
    p = Path(cfg.paths.data_dir) / "research" / f"audience-{lang}.json"
    if p.exists():
        try:
            a = json.loads(p.read_text())
            lines.append("WHAT OUR OWN AUDIENCE TOLD US (from comments and watch data): " + a.get("summary", ""))
            if a.get("asks"):
                lines.append("Topics viewers asked for: " + "; ".join(a["asks"][:10]))
        except Exception:  # noqa: BLE001
            pass
    return ("\n\n" + "\n".join(lines) + "\n") if lines else ""
