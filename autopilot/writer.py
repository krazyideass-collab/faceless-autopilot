"""Topic selection + script writing with an LLM (Anthropic Messages API)."""
from __future__ import annotations

import json
import logging
import re

import requests

log = logging.getLogger(__name__)

SYSTEM = """You are the head writer of a faceless short-video channel. You write original,
accurate, genuinely interesting scripts — never generic filler. Every video must teach
the viewer something specific they did not know. You only state facts you are highly
confident are true; you never invent statistics, quotes, dates or studies. If a trend
is breaking news, you do NOT report on it (your knowledge may be outdated) — instead you
find an evergreen, factual angle connected to it (the science, history or 'how it works'
behind it), or you skip it. Avoid viral "fun facts" that experts dispute or that are
oversimplified myths; if the scientific picture is contested, either say so plainly in the
script or pick a different topic. Never write absolute claims ("never", "always", "only")
unless they are literally true. Return only valid JSON, no markdown fences."""

PROMPT = """CHANNEL: {name}
NICHE: {niche}
AUDIENCE: {audience}
LANGUAGE: {language_rule}
FORMAT FOR THIS VIDEO: {format_id} — {format_brief}

TODAY'S TRENDS ({region}) — use one if it can honestly connect to the niche, otherwise pick a strong evergreen topic in the niche:
{trends}

DO NOT repeat or closely resemble these recent topics:
{recent}

NEVER cover: {avoid}

Write a vertical short (target {target_words} spoken words, about {seconds} seconds).
Rules:
- First line is a scroll-stopping hook (curiosity gap, no clickbait lies).
- Short punchy sentences written for the ear. No emojis in narration.
- Split narration into {min_scenes}-{max_scenes} scenes; each scene gets a concrete 2-4 word English stock-footage search query that literally shows something on screen (e.g. "rocket launch night", "honey bee flower"), never abstract words.
- End with a one-line payoff, then the call to action: "{cta}"
- Title: max 70 characters, accurate, intriguing.

Return JSON exactly in this shape:
{{
  "topic": "short topic label",
  "trend_used": "the trend title you used, or null",
  "title": "...",
  "hook_text": "max 6 words shown on screen in the first seconds",
  "scenes": [{{"narration": "...", "visual_query": "...", "alt_query": "a different 2-3 word fallback search"}}],
  "music_mood": "one of: upbeat, curious, epic, calm, mysterious, playful",
  "description": "2-3 sentence YouTube description, factual",
  "tags": ["8-15 lowercase youtube tags"],
  "hashtags": ["#5-8 hashtags"],
  "instagram_caption": "engaging caption, 1-3 lines + hashtags",
  "confidence_notes": "one line on why the facts are reliable"
}}"""

LANG_RULES = {
    "en": "Simple, clear English (Indian + global audience friendly).",
    "hi": "Natural spoken Hindi in Devanagari script. visual_query, tags stay in English.",
    "hinglish": "Conversational Hinglish written in Roman script. visual_query stays in English.",
}


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start:end + 1])


def _validate(script: dict) -> dict:
    required = ["topic", "title", "scenes", "description", "tags", "instagram_caption"]
    missing = [k for k in required if not script.get(k)]
    if missing:
        raise ValueError(f"LLM script missing fields: {missing}")
    scenes = [s for s in script["scenes"] if s.get("narration", "").strip()]
    if len(scenes) < 3:
        raise ValueError("LLM script has fewer than 3 scenes")
    for s in scenes:
        s["visual_query"] = (s.get("visual_query") or script["topic"]).strip()[:60]
    script["scenes"] = scenes
    script["title"] = script["title"].strip()[:100]
    script.setdefault("hook_text", script["title"][:40])
    script.setdefault("hashtags", [])
    script.setdefault("music_mood", "curious")
    script["tags"] = [t.strip("#").strip() for t in script["tags"]][:20]
    return script


def call_anthropic(api_key: str, model: str, system: str, prompt: str,
                   max_tokens: int = 3000, temperature: float = 0.9) -> str:
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json={"model": model, "max_tokens": max_tokens, "temperature": temperature,
              "system": system, "messages": [{"role": "user", "content": prompt}]},
        timeout=120,
    )
    if r.status_code >= 400:
        raise RuntimeError(f"Anthropic API {r.status_code}: {r.text[:400]}")
    return "".join(b.get("text", "") for b in r.json().get("content", []))


def call_gemini(api_key: str, model: str, system: str, prompt: str,
                max_tokens: int = 8192, temperature: float = 0.9) -> str:
    base = "https://generativelanguage.googleapis.com/v1beta"
    body = {"systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature,
                                 "maxOutputTokens": max(max_tokens, 8192),
                                 "responseMimeType": "application/json"}}
    r = requests.post(f"{base}/models/{model}:generateContent", params={"key": api_key},
                      json=body, timeout=180)
    if r.status_code == 404:  # model name retired → pick the newest available Flash model
        models = requests.get(f"{base}/models", params={"key": api_key}, timeout=30).json()
        flash = [m["name"].split("/")[-1] for m in models.get("models", [])
                 if "flash" in m["name"] and "generateContent" in m.get("supportedGenerationMethods", [])
                 and not any(x in m["name"] for x in ("image", "tts", "live", "audio", "lite"))]
        if not flash:
            raise RuntimeError("No Gemini Flash model available for this key")
        log.warning("Gemini model %s not found, using %s", model, sorted(flash)[-1])
        r = requests.post(f"{base}/models/{sorted(flash)[-1]}:generateContent",
                          params={"key": api_key}, json=body, timeout=180)
    if r.status_code >= 400:
        raise RuntimeError(f"Gemini API {r.status_code}: {r.text[:400]}")
    cands = r.json().get("candidates") or [{}]
    return "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))


class LLM:
    """Picks the script-writing model: Anthropic Claude if a key is set, else Google Gemini
    (Gemini's API has a free tier)."""

    def __init__(self, cfg, anthropic_key: str | None, gemini_key: str | None):
        want = cfg.llm.get("provider", "auto")
        if want in ("auto", "anthropic") and anthropic_key:
            self.provider, self.key, self.model = "anthropic", anthropic_key, cfg.llm.model
        elif want in ("auto", "gemini") and gemini_key:
            self.provider, self.key = "gemini", gemini_key
            self.model = cfg.llm.get("gemini_model", "gemini-flash-latest")
        else:
            raise RuntimeError("No script-writing key: set GEMINI_API_KEY (free) or ANTHROPIC_API_KEY")

    def complete(self, system: str, prompt: str, max_tokens: int = 3000,
                 temperature: float = 0.9) -> str:
        fn = call_anthropic if self.provider == "anthropic" else call_gemini
        return fn(self.key, self.model, system, prompt, max_tokens, temperature)


def write_script(cfg, llm: "LLM", fmt: dict, trends: list[dict],
                 recent_topics: list[str]) -> dict:
    ch = cfg.channel
    seconds = min(int(cfg.render.max_short_seconds), 55)
    trend_lines = "\n".join(
        f"- {t['title']} ({t['source']}, {t.get('traffic','')}) — {'; '.join(c for c in t.get('context', []) if c)[:160]}"
        for t in trends[:30]) or "- (no trend data today)"
    prompt = PROMPT.format(
        name=ch.name, niche=ch.niche.strip(), audience=ch.audience,
        language_rule=LANG_RULES.get(ch.language, LANG_RULES["en"]),
        format_id=fmt["id"], format_brief=fmt["brief"], region=ch.region,
        trends=trend_lines,
        recent="\n".join(f"- {t}" for t in recent_topics[:40]) or "- (none yet)",
        avoid="; ".join(cfg.safety.avoid_topics),
        target_words=int(seconds * 2.6), seconds=seconds,
        min_scenes=5, max_scenes=9, cta=ch.call_to_action,
    )
    last_err = None
    for attempt in range(3):
        try:
            raw = llm.complete(SYSTEM, prompt, cfg.llm.max_tokens, cfg.llm.temperature)
            script = _validate(_extract_json(raw))
            script["format"] = fmt["id"]
            if cfg.llm.get("polish_pass", True):
                script = polish(cfg, llm, script)
            return script
        except Exception as e:  # noqa: BLE001
            last_err = e
            log.warning("writer attempt %d failed: %s", attempt + 1, e)
    raise RuntimeError(f"Script generation failed: {last_err}")


POLISH = """You are a ruthless short-form video editor. Improve this script JSON for
retention while keeping every fact accurate (remove any claim you are not certain of):
- The first sentence must hook within 1.5 seconds (specific, surprising, concrete).
- Cut filler, hedges and repetition; vary sentence length for rhythm; write for the ear.
- Each scene should land one clear idea; add an open loop early that pays off at the end.
- Make visual_query/alt_query literal, filmable stock-footage searches.
- Keep the same JSON schema and roughly the same length. Return only JSON.

SCRIPT:
{script}"""


def polish(cfg, llm: "LLM", script: dict) -> dict:
    try:
        raw = llm.complete(SYSTEM, POLISH.format(script=json.dumps(script, ensure_ascii=False)),
                             cfg.llm.max_tokens, 0.5)
        better = _validate(_extract_json(raw))
        better["format"] = script["format"]
        return better
    except Exception as e:  # noqa: BLE001
        log.warning("polish pass failed, keeping first draft: %s", e)
        return script


def demo_script(fmt_id: str = "facts_list") -> dict:
    """Offline sample used by `run.py demo` to test rendering without API keys."""
    return _validate({
        "topic": "Octopus intelligence", "trend_used": None, "format": fmt_id,
        "title": "Octopuses Have 3 Hearts and Blue Blood",
        "hook_text": "This animal breaks every rule",
        "scenes": [
            {"narration": "This animal has three hearts, blue blood, and arms that can taste.", "visual_query": "octopus underwater"},
            {"narration": "Meet the octopus. Two of its hearts pump blood through the gills, and the third pumps it to the rest of the body.", "visual_query": "octopus swimming reef"},
            {"narration": "Its blood is blue because it uses a copper-based protein called hemocyanin instead of iron.", "visual_query": "blue ocean water"},
            {"narration": "About two thirds of its neurons are in its arms, so each arm can explore on its own.", "visual_query": "octopus tentacles closeup"},
            {"narration": "And the suckers carry chemical receptors, so an octopus tastes what it touches.", "visual_query": "octopus suckers"},
            {"narration": "Three hearts, blue blood, thinking arms. Follow for a new mind-blowing fact every day.", "visual_query": "deep sea light"},
        ],
        "description": "Octopuses have three hearts, copper-based blue blood and most of their neurons in their arms.",
        "tags": ["octopus", "animal facts", "science facts", "marine biology", "did you know"],
        "hashtags": ["#facts", "#octopus", "#science", "#shorts"],
        "music_mood": "curious",
        "instagram_caption": "3 hearts. Blue blood. Arms that taste. 🐙 #facts #octopus #science",
        "confidence_notes": "Well-established marine biology.",
    })


MIX_PROMPT = """You name and describe long-form background-music mixes for a YouTube channel.
Genre/mood family: {genres}. Avoid repeating these recent mix themes: {recent}.
Invent ONE fresh scene/theme (e.g. "rainy Mumbai night", "quiet library at dawn").
Return JSON only:
{{"theme": "...", "title": "max 80 chars, e.g. 'Rainy Night Lofi 🌧️ 1 Hour Chill Beats to Study & Relax'",
  "subtitle": "3-5 words shown on screen",
  "visual_query": "2-4 word literal landscape stock-video search matching the theme",
  "description": "2-3 sentences", "tags": ["10-15 tags"]}}"""

MIX_FALLBACKS = [
    {"theme": "rainy night window", "visual_query": "rain window night", "subtitle": "rain • lofi • focus"},
    {"theme": "sunset city rooftop", "visual_query": "city sunset timelapse", "subtitle": "golden hour beats"},
    {"theme": "misty mountain morning", "visual_query": "misty mountains morning", "subtitle": "calm • breathe • focus"},
    {"theme": "late night study", "visual_query": "desk lamp night", "subtitle": "study with me"},
    {"theme": "ocean waves dusk", "visual_query": "ocean waves sunset", "subtitle": "drift away"},
]


def mix_meta(cfg, llm: "LLM | None", minutes: int, recent: list[str]) -> dict:
    if llm:
        try:
            raw = llm.complete("Return only valid JSON.",
                                 MIX_PROMPT.format(genres=cfg.music.long_mix_genres_hint,
                                                   recent="; ".join(recent[:10]) or "none"),
                                 800, 1.0)
            m = _extract_json(raw)
            if m.get("title") and m.get("visual_query"):
                m.setdefault("tags", [])
                m.setdefault("subtitle", m.get("theme", ""))
                m.setdefault("description", "")
                return m
        except Exception as e:  # noqa: BLE001
            log.warning("mix_meta LLM failed: %s", e)
    import random
    fb = dict(random.choice([f for f in MIX_FALLBACKS if f["theme"] not in recent] or MIX_FALLBACKS))
    fb["title"] = f"{fb['theme'].title()} — {minutes} Min Lofi Mix to Study, Work & Relax"
    fb["description"] = "A calm, hand-picked mix for focus, study and relaxing."
    fb["tags"] = ["lofi", "study music", "chill beats", "focus music", "relaxing music"]
    return fb
