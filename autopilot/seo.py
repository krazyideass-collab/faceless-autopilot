"""SEO hashtags + tags generated from each video's own content and today's trends.

Signals (all free, no extra keys):
  - YouTube search autocomplete for the topic (what people actually type)
  - tags of today's trending YouTube videos that overlap the topic
  - Google Trends titles for the region
An LLM editor then picks, per platform, within the platforms' rules:
  - YouTube: the first 3 hashtags show above the title, so they go first; hashtags stay
    well under YouTube's 60-hashtag cut-off (more than 60 → all ignored); 10-15 search tags.
  - Instagram: hard limit of 5 hashtags per Reel since Dec 2025 → exactly 3-5, mixing
    broad / mid / niche; keywords also woven into the caption (Instagram search reads captions).
"""
from __future__ import annotations

import json
import logging
import re

import requests

log = logging.getLogger(__name__)
IG_MAX = 5
YT_MAX = 15

PROMPT = """You are a YouTube + Instagram SEO specialist. Pick hashtags and tags for this video.

VIDEO TOPIC: {topic}
TITLE: {title}
NARRATION: {narration}
CHANNEL NICHE: {niche}
REGION: {region}
VIDEO LANGUAGE: {lang}

WHAT PEOPLE SEARCH (YouTube autocomplete for this topic): {suggest}
TAGS ON TODAY'S TRENDING VIDEOS THAT OVERLAP THIS TOPIC: {trend_tags}
TODAY'S TRENDING SEARCHES: {trends}

Rules:
- Every hashtag must honestly describe THIS video (YouTube/Instagram penalise misleading tags).
- Prefer phrases people actually search (use the autocomplete list) over invented ones.
- Use a trending tag only if it genuinely matches the video.
- Hashtags: lowercase, no spaces or punctuation, no emojis, 3-25 characters.
- YouTube "yt_hashtags": 8-{yt_max} hashtags, ordered by importance — the first 3 are shown above
  the title, so make them: 1) the exact subject, 2) the broader topic, 3) the niche/format.
- YouTube "yt_tags": 10-15 search tags (plain words, may contain spaces), most specific first,
  including 2-3 long-tail questions people type (from autocomplete).
- Instagram "ig_hashtags": exactly {ig_max} hashtags (Instagram allows 5 maximum):
  1 broad (large audience), 2 mid-size topic tags, 2 niche/specific tags.
- "ig_keywords": 3-5 plain keywords to weave into the Instagram caption (IG search reads captions).
- If the video is in Hinglish/Hindi: include 2-3 Hindi-audience hashtags people really follow
  (e.g. #factsinhindi #hindifacts #gyaan) and search phrases typed in Roman Hinglish
  (e.g. "black hole kya hai"), next to the English subject tags.
- Never use religious, political or tragedy-related tags.
- "primary_keyword": the single search phrase the title should contain.

Return JSON only:
{{"primary_keyword": "...", "yt_hashtags": ["#..."], "yt_tags": ["..."],
  "ig_hashtags": ["#..."], "ig_keywords": ["..."]}}"""


def youtube_suggest(query: str, region: str = "IN", n: int = 10) -> list[str]:
    """YouTube search autocomplete (public endpoint)."""
    try:
        r = requests.get("https://suggestqueries.google.com/complete/search",
                         params={"client": "firefox", "ds": "yt", "q": query, "gl": region.lower(),
                                 "hl": "en"}, timeout=15,
                         headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        data = json.loads(r.text)
        return [s for s in data[1] if isinstance(s, str)][:n]
    except Exception as e:  # noqa: BLE001
        log.debug("youtube suggest failed for %r: %s", query, e)
        return []


def _clean_tag(t: str) -> str:
    t = re.sub(r"[^0-9a-zA-Zऀ-ॿ]", "", t.lstrip("#")).lower()
    return f"#{t}" if 3 <= len(t) <= 30 else ""


def _dedupe(tags: list[str]) -> list[str]:
    return [t for t in dict.fromkeys(t for t in tags if t)]


def _topic_words(script: dict) -> set[str]:
    text = " ".join([script.get("topic", ""), script.get("title", ""),
                     script.get("visual_topic", "")]).lower()
    return {w for w in re.findall(r"[a-z]{4,}", text)}


def gather_signals(script: dict, trends: list[dict], region: str) -> dict:
    topic = script.get("topic") or script.get("title", "")
    suggest = youtube_suggest(topic, region)
    vt = script.get("visual_topic")
    if vt and vt.lower() not in topic.lower():
        suggest += youtube_suggest(vt, region, 6)
    words = _topic_words(script)
    trend_tags = []
    for t in trends:
        if t.get("source") == "youtube_popular":
            for tag in ", ".join(t.get("context", [])).split(","):
                tag = tag.strip()
                if tag and words & set(re.findall(r"[a-z]{4,}", tag.lower())):
                    trend_tags.append(tag)
    return {"suggest": _dedupe(suggest)[:15], "trend_tags": _dedupe(trend_tags)[:15],
            "trends": [t["title"] for t in trends if t.get("source") == "google_trends"][:15]}


def optimize(cfg, llm, script: dict, trends: list[dict], platform: str = "both") -> dict:
    """Adds seo = {primary_keyword, yt_hashtags, yt_tags, ig_hashtags, ig_keywords} to script."""
    sig = gather_signals(script, trends, cfg.channel.region)
    narration = " ".join(sc["narration"] for sc in script.get("scenes", []))[:1500]
    seo = {}
    if llm is not None:
        try:
            raw = llm.complete("Return only valid JSON.", PROMPT.format(
                topic=script.get("topic", ""), title=script.get("title", ""), narration=narration,
                niche=cfg.channel.niche.strip(), region=cfg.channel.region,
                suggest="; ".join(sig["suggest"]) or "none",
                trend_tags="; ".join(sig["trend_tags"]) or "none",
                trends="; ".join(sig["trends"]) or "none",
                lang={"hinglish": "Hinglish (Roman script)", "hi": "Hindi"}.get(cfg.channel.language, "English"),
                yt_max=YT_MAX, ig_max=IG_MAX), 1500, 0.4)
            seo = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        except Exception as e:  # noqa: BLE001
            log.warning("SEO hashtag step failed (%s) — using script hashtags", e)
    base = [_clean_tag(h) for h in script.get("hashtags", [])]
    brand = [_clean_tag(h) for h in cfg.channel.get("hashtags", [])]
    yt = _dedupe([_clean_tag(h) for h in seo.get("yt_hashtags", [])] + base + brand)
    if platform in ("youtube", "both", "hindi") and "#shorts" not in yt and script.get("kind", "short") == "short":
        yt.insert(3 if len(yt) >= 3 else len(yt), "#shorts")
    ig = _dedupe([_clean_tag(h) for h in seo.get("ig_hashtags", [])] + base)[:IG_MAX]
    tags = _dedupe([t.strip().lower() for t in seo.get("yt_tags", []) if t.strip()]
                   + [s.lower() for s in sig["suggest"][:4]] + script.get("tags", []))
    # YouTube caps the tags field at 500 characters
    out_tags, total = [], 0
    for t in tags:
        if total + len(t) + 1 > 480:
            break
        out_tags.append(t)
        total += len(t) + 1
    script["seo"] = {"primary_keyword": seo.get("primary_keyword") or script.get("topic", ""),
                     "yt_hashtags": yt[:YT_MAX], "yt_tags": out_tags, "ig_hashtags": ig,
                     "ig_keywords": seo.get("ig_keywords", [])[:5], "signals": sig}
    log.info("SEO: yt=%s | ig=%s", " ".join(yt[:5]), " ".join(ig))
    return script


def strip_hashtags(text: str) -> str:
    return re.sub(r"(?:\s*#[\wऀ-ॿ]+)+", "", text).strip()
