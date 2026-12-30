"""Topic selection + script writing with an LLM (Anthropic Messages API)."""
from __future__ import annotations

import json
import logging
import re

import requests

from .dedupe import repeat_of

log = logging.getLogger(__name__)

SYSTEM = """You are the head writer of a viral short-form channel that is famous for one thing:
people never swipe away. You write like a gifted storyteller talking to a friend — witty,
vivid, specific, a little dramatic — never like a textbook, a news anchor or an AI.
Every script teaches something genuinely surprising AND is entertaining for its own sake.

Accuracy is non-negotiable: state only facts you are highly confident are true; never invent
numbers, quotes, dates or studies; avoid viral "fun facts" that experts dispute or that are
oversimplified myths; never use absolute words ("never", "always", "only") unless literally
true. If a trend is breaking news, don't report it (your knowledge may be outdated) — use an
evergreen angle behind it, or skip it. Return only valid JSON, no markdown fences."""

PROMPT = """CHANNEL: {name}
NICHE: {niche}
AUDIENCE: {audience}
LANGUAGE: {language_rule}
FORMAT FOR THIS VIDEO: {format_id} — {format_brief}
PLATFORM: {platform_brief}

TODAY'S TRENDS ({region}). Use one ONLY if it leads to a jaw-dropping, evergreen story that fits
the niche; otherwise ignore them and pick the most irresistible topic you can find in the niche
({topic_ideas}):
{trends}

HARD RULE — skip any trend or topic touching religion, gods, temples/mosques/churches, caste,
politics, politicians, elections, communal or India-Pakistan conflict, war, terrorism, crime,
deaths, accidents, disasters, health/medical claims, money/investing tips, sexual content or
real celebrities' private lives. Pick a safe evergreen science/space/tech/nature/history topic.

DO NOT repeat or closely resemble these recent topics:
{recent}

NEVER cover: {avoid}

Write a {seconds}-second vertical short — {min_words}-{max_words} spoken words — engineered for
100% retention. Follow this structure exactly:

1. HOOK (first sentence, max 9 words, spoken in under 2 seconds). Viewers decide to swipe in
   the first second, so start MID-ACTION on the most shocking fact, never with context. Use one
   of these proven shapes:
   - "This [thing on screen] can [impossible feat]." (points at what they're seeing)
   - a hard number with contrast: "One spoonful of this weighs more than a car."
   - a flat contradiction of what everyone believes: "Bananas are radioactive. Seriously."
   No "Did you know", no "Have you ever", no greetings, no "Today we...", no question that can be
   answered "no", no setup. The hook must be TRUE and fully paid off later.
2. OPEN LOOP (next 1-2 sentences). Why this matters to "you", AND plant a promise that is only
   paid off in the very last line (e.g. "...aur sabse pagal baat end mein hai" / "but the craziest
   part is how it ends"). Viewers who are promised a payoff stay for it.
3. ESCALATION (3-4 beats). Each beat reveals something more surprising than the last and ends
   with a pull-forward line ("But that's not the strangest part." / "And then it got worse.").
   Use one vivid comparison that makes a number tangible (e.g. {comparison_example}). Light, smart humour at least once.
   Never let 6-8 seconds pass without a new surprise, question or twist (micro re-hooks).
4. GUESS (around 70-80% through, max 16 words). Ask viewers to GUESS the final answer as a
   topic-specific EITHER/OR in one word ("Comment karo: A ya B?" / "Guess: yes or no?"), and in the
   same breath nudge them to send it to a SPECIFIC kind of friend (the foodie friend, the space nerd,
   the one who drives...). This turns the ending into a reveal people wait for, drives comments
   (binary questions get far more) and DM shares (the #1 reach signal). Never generic, never begging.
5. PAYOFF = THE LAST LINE. The single most satisfying reveal, answering both the hook and the
   guess, comes at the very end. No summary, no recap, no goodbye, no "so that's why...": the video
   ends within a second of the reveal, and the reveal is phrased so it flows back into the first
   sentence when the video loops (Shorts and Reels auto-loop; rewatches are gold). It must still be a
   COMPLETE sentence ending in . ! or ?: never stop halfway ("because", "kyunki", "toh", "and").

FIRST FRAME = BEST SHOT: scene 1's visual_query must be the single most striking, dramatic image
of the whole topic (the payoff visual — the giant thing, the explosion, the impossible view),
filmed close and in motion. Never a generic establishing shot, a person talking, text or a map.

SOUND HUMAN, NOT AI (the voice is read by TTS, so the TEXT must carry the humanity):
- Write exactly how a real person talks to a friend: contractions, natural asides, the odd
  "okay", "honestly", "wait", "here's the thing" (max 2 per script), a self-correction once
  ("it's huge — no, it's ridiculous").
- Join related thoughts with commas so they flow; use periods only at real sentence ends.
  Use at most one "..." and one em-dash "—" per scene for natural thinking pauses.
- Vary sentence length a lot. Never three short sentences of the same rhythm in a row.
- No lists read aloud, no "firstly/secondly", no "In conclusion", no textbook phrasing.
- "delivery" per scene: OPTIONAL one voice-direction tag for that line, chosen only from
  [warmly], [thoughtfully], [cheerfully], [soft laugh], [whispers], [short pause] — or "".
  Use 2-4 tags in the whole script, where a human would naturally change tone (a whisper for a
  secret, a soft laugh after a joke, thoughtfully before a reveal). Never tag the hook.
Style rules: write for the ear; contractions; short punchy sentences (mostly under 14 words)
mixed with the occasional longer one for rhythm; talk to "you"; specific numbers and names over
vague words. Banned: "Did you know", "In this video", "Let's dive in", "fascinating",
"Imagine a world", "Stay tuned", "mind-blowing", rhetorical filler, lists of adjectives.

Split the narration into {min_scenes}-{max_scenes} scenes (one idea each, matching the beats).
VISUALS — footage comes from free stock libraries (Pixabay/Pexels), searched by keyword, so:
- visual_query: 1-3 plain English words naming the main THING ON SCREEN for that line, the way a
  stock library would tag it: concrete nouns, no verbs, no adjectives of feeling, no abstract
  ideas. Good: "headphones", "airplane cabin", "sound wave", "astronaut", "coal mine".
  Bad: "faking silence", "terrifying speed", "hand holding chunk of black anthracite coal".
- alt_query: a different 1-2 word concrete noun for the same line (a simpler or wider subject).
- Every query must clearly belong to THIS video's subject — never generic words like "person",
  "hand", "background", "abstract", "light" on their own.
Also give "visual_topic": the 1-2 word main subject of the whole video (e.g. "headphones").

LANGUAGE CHECK before you answer — every "narration" line must be written in: {language_rule}

Return JSON exactly in this shape:
{{
  "topic": "short topic label",
  "trend_used": "the trend title you used, or null",
  "title": "max 60 characters. START with the 2-4 words people actually type into YouTube search for this subject (e.g. 'Colossal squid eyes: ...', 'Makhana kaise banta hai? ...', 'Pressure cooker science: ...'), then the curiosity hook. Honest, no clickbait lies",
  "visual_topic": "1-2 word main subject",
  "hook_text": "2-4 words on screen from frame one: a number, an extreme or a contradiction (e.g. '1 SPOON = 1 CAR', 'NOT A MOUNTAIN') — adds to the spoken hook, never repeats it",
  "scenes": [{{"narration": "...", "delivery": "", "visual_query": "...", "alt_query": "..."}}],
  "share_text": "max 6 words shown on screen mid-video naming the SPECIFIC friend to send it to, e.g. 'Send this to your gym buddy' / 'Foodie dost ko bhejo'",
  "music_mood": "one of: upbeat, curious, epic, calm, mysterious, playful",
  "description": "2-3 sentence YouTube description that adds one extra fact",
  "tags": ["8-15 lowercase youtube tags"],
  "hashtags": ["#5-8 hashtags"],
  "instagram_caption": "FIRST LINE = plain searchable keywords for the subject (Instagram ranks captions like search, e.g. 'Black holes explained: what happens if you fall in'), then 1 line teasing the payoff, then the either/or question. No hashtags.",
  "pinned_comment": "an either/or question about the video that anyone can answer in one word, e.g. 'Team A or Team B? 👇'",
  "confidence_notes": "one line on why every fact is reliable"
}}"""

LANG_RULES = {
    "en": "Simple, clear English (Indian + global audience friendly).",
    "hi": "Natural spoken Hindi in Devanagari script. visual_query, tags stay in English.",
    "hinglish": ("Conversational Hinglish exactly as young urban Indians speak and text it, written in "
                 "ROMAN script only (no Devanagari): mostly Hindi grammar with natural English words, "
                 "e.g. 'Socho, agar Earth ek second ke liye ruk jaye toh kya hoga?'. Use 'aap'/'tum' "
                 "consistently (prefer 'tum' for a friendly vibe), natural fillers like 'yaar', 'matlab', "
                 "'socho', 'sach mein' (max 2-3 per script). Simple spellings people actually type "
                 "(hai, nahi, kyun, bahut). title, description, instagram_caption, share_text, "
                 "pinned_comment and hook_text also in Roman Hinglish; tags mix Hinglish and English; "
                 "visual_query and alt_query stay in plain English."),
}


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    chunk = text[start:end + 1]
    try:
        return json.loads(chunk)
    except json.JSONDecodeError:
        try:                                  # free open-source repair of slightly broken model JSON
            from json_repair import repair_json
            fixed = repair_json(chunk if chunk else text, return_objects=True)
            if isinstance(fixed, dict) and fixed:
                log.info("JSON repaired")
                return fixed
        except ImportError:
            pass
        raise


# Never allowed anywhere in a script (religion, caste, politics, communal, terror, sexual).
HARD_BLOCK = re.compile(
    r"\b(relig\w*|bhagwan|allah|jesus|hindu\w*|muslim\w*|islam\w*|christian\w*|sikh\w*|"
    r"temple|mandir|masjid|mosque|church|gurudwara|puja|pooja|namaz|ramadan|ramzan|"
    r"caste|dalit|brahmin|communal|riot\w*|politic\w*|election\w*|bjp|aap party|"
    r"modi|rahul gandhi|parliament|lok sabha|rajya sabha|terror\w*|porn\w*|sexual|sexy|nude)\b", re.I)
# Trending NEWS to drop before the writer even sees it (broad: news about these is never evergreen).
TREND_BLOCK = re.compile(
    r"\b(god|gods|goddess|deity|minister|cm|pm|congress|vote\w*|pakistan|war|army|blast|bomb\w*|"
    r"murder\w*|rape|crime|arrest\w*|accident\w*|killed|death|dies|died|dead|suicide|disaster|"
    r"stampede|earthquake|flood\w*|cancer|covid|vaccine|disease|hospital|stock\w*|share price|"
    r"sensex|nifty|crypto|bitcoin|loan|ipo|court|verdict|case|police|sharab|daru|alcohol|beer|whisky|cigarette|smoking|tobacco|drugs?|ganja|mytholog\w*|russia\w*|ukrain\w*|israel\w*|gaza|palestin\w*|iran\w*|missile\w*|nuclear weapon\w*|military)\b", re.I)
# Not allowed as the SUBJECT of a video (topic/title). Science words like "star dies" are fine.
TOPIC_BLOCK = re.compile(
    r"\b(god|gods|goddess|deity|war|terror\w*|murder\w*|rape|crime|suicide|cancer|covid|vaccine|"
    r"cure|stock market|sensex|nifty|crypto|bitcoin|loan|ipo|police|court|sharab|daru|alcohol|cigarette|smoking|tobacco|drugs?)\b", re.I)


def sensitive_hit(text: str, level: str = "topic") -> str | None:
    """Return the blocked word (or None). level: 'trend' (broad), 'topic', 'narration' (hard only)."""
    text = text or ""
    m = HARD_BLOCK.search(text)
    if not m and level == "trend":
        m = TREND_BLOCK.search(text)
    if not m and level == "topic":
        m = TOPIC_BLOCK.search(text)
    return m.group(0) if m else None


def is_sensitive(text: str, subject: bool = True) -> bool:
    return bool(sensitive_hit(text, "topic" if subject else "narration"))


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
    allowed = {"[warmly]", "[thoughtfully]", "[cheerfully]", "[soft laugh]", "[whispers]", "[short pause]"}
    for i, s in enumerate(scenes):
        d = (s.get("delivery") or "").strip().lower()
        s["delivery"] = d if d in allowed and i > 0 else ""
        s["narration"] = re.sub(r"\[[^\]]{1,30}\]", "", s["narration"]).strip()  # tags never in captions
    hit = sensitive_hit(script.get("topic", "") + " " + script.get("title", ""), "topic") or \
        sensitive_hit(" ".join(s["narration"] for s in scenes), "narration")
    if hit:
        raise ValueError(f"sensitive topic rejected (matched '{hit}')")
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
    if model.startswith("gemma"):
        # Gemma (free, high daily limit): no system instruction or JSON mode → put both in the prompt
        body = {"contents": [{"role": "user", "parts": [{"text": f"{system}\n\n{prompt}\n\n"
                                                                "Answer with the JSON only."}]}],
                "generationConfig": {"temperature": temperature, "maxOutputTokens": 8192}}
    else:
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": temperature,
                                     "maxOutputTokens": max(max_tokens, 8192),
                                     "responseMimeType": "application/json"}}
    import time
    for attempt in range(2):   # free tier: ride out short 429 (rate) / 503 (busy) bursts
        try:
            r = requests.post(f"{base}/models/{model}:generateContent", params={"key": api_key},
                              json=body, timeout=110)
        except requests.exceptions.Timeout:
            if attempt == 1:
                raise RuntimeError("Gemini API 503: timed out")
            continue
        if r.status_code not in (429, 500, 503):
            break
        time.sleep(20 * (attempt + 1))
    if r.status_code == 404 and model.startswith("gemma"):
        raise RuntimeError(f"Gemini API 503: {model} not available")
    if r.status_code == 404:  # model name retired → pick the newest available Flash model
        models = requests.get(f"{base}/models", params={"key": api_key}, timeout=30).json()
        flash = [m["name"].split("/")[-1] for m in models.get("models", [])
                 if "flash" in m["name"] and "generateContent" in m.get("supportedGenerationMethods", [])
                 and not any(x in m["name"] for x in ("image", "tts", "live", "audio", "lite", "omni"))]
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

    def __init__(self, cfg, anthropic_key: str | None, gemini_key: str | None,
                 extra_gemini_keys: list[str] | None = None):
        want = cfg.llm.get("provider", "auto")
        if want in ("auto", "anthropic") and anthropic_key:
            self.provider, self.key, self.model = "anthropic", anthropic_key, cfg.llm.model
        elif want in ("auto", "gemini") and gemini_key:
            self.provider, self.key = "gemini", gemini_key
            # optional extra free keys from OTHER Google Cloud projects (free quota is per project)
            self.keys = [gemini_key] + [k for k in (extra_gemini_keys or []) if k and k != gemini_key]
            self.model = cfg.llm.get("gemini_model", "gemini-flash-latest")
            self.fallbacks = list(cfg.llm.get("gemini_fallback_models") or [])
        else:
            raise RuntimeError("No script-writing key: set GEMINI_API_KEY (free) or ANTHROPIC_API_KEY")

    def complete(self, system: str, prompt: str, max_tokens: int = 3000,
                 temperature: float = 0.9) -> str:
        if self.provider == "anthropic":
            return call_anthropic(self.key, self.model, system, prompt, max_tokens, temperature)
        # each Gemini model has its own free-tier quota: fall through them on quota errors,
        # then through any extra keys; Gemma models (huge free limits) come last
        last = None
        models = [self.model] + [x for x in self.fallbacks if x != self.model]
        for ki, key in enumerate(self.keys):
            for m in models:
                try:
                    out = call_gemini(key, m, system, prompt, max_tokens, temperature)
                    if ki or m.startswith("gemma"):
                        log.info("LLM: answered by %s%s", m, f" (key {ki + 1})" if ki else "")
                    return out
                except RuntimeError as e:
                    last = e
                    if " 429" not in str(e) and " 503" not in str(e):
                        raise
                    log.warning("Gemini %s busy/out of quota — trying next model", m)
        raise last


WINNERS_BLOCK = """
PROVEN WINNERS — the best-performing videos in our niche on this platform right now
(views / likes / comments, creator, title or caption):
{winners}

LEARN FROM THEM, DON'T COPY THEM. Work out WHY the top ones won (topic angle, the curiosity gap
in the hook, the title pattern, how surprising the payoff is, comparisons used). Then pick a topic
CLOSELY RELATED to one of the top 3 (same subject area or the same kind of question) but with a
fresh angle or a different example, and write a fully original video. Never reuse their wording,
title, facts in the same order, or mention any creator. Put the winner you learned from in
"trend_used" as "inspired by: <its title>".
"""


class Repeat(ValueError):
    def __init__(self, reason: str, topic: str, earlier: str):
        super().__init__(reason)
        self.topic, self.earlier = topic, earlier


def write_script(cfg, llm: "LLM", fmt: dict, trends: list[dict],
                 recent_topics: list[str], winners: list[dict] | None = None,
                 extra: str = "", series_part: int | None = None,
                 posted: list[dict] | None = None) -> dict:
    """posted = dedupe.load_posted(...): a script that repeats one of them is thrown away and
    rewritten; if every attempt repeats something, nothing is made (better no post than a repeat)."""
    ch = cfg.channel
    seconds = int(fmt.get("seconds") or cfg.render.get("target_short_seconds", 50))
    trends = [t for t in trends if not sensitive_hit(t.get("title", "") + " " + " ".join(t.get("context", [])), "trend")]
    trend_lines = "\n".join(
        f"- {t['title']} ({t['source']}, {t.get('traffic','')}) — {'; '.join(c for c in t.get('context', []) if c)[:160]}"
        for t in trends[:30]) or "- (no trend data today)"
    prompt = PROMPT.format(
        name=ch.name, niche=ch.niche.strip(), audience=ch.audience,
        language_rule=ch.get("language_rule") or LANG_RULES.get(ch.language, LANG_RULES["en"]),
        format_id=fmt["id"], format_brief=fmt["brief"], region=ch.region,
        platform_brief=(cfg.get("platform_brief") or "YouTube Shorts and Instagram Reels").strip(),
        trends=trend_lines,
        recent="\n".join(f"- {t}" for t in recent_topics[:120]) or "- (none yet)",
        avoid="; ".join(cfg.safety.avoid_topics),
        min_words=int(seconds * 2.2), max_words=int(seconds * 2.5), seconds=seconds,
        min_scenes=6, max_scenes=9,
        topic_ideas=ch.get("topic_ideas") or (
            "weird science, hidden history, space, the human body, animals, engineering marvels, "
            "India's untold stories, everyday things with crazy origins"),
        comparison_example=ch.get("comparison_example") or "\"that's like stacking 40\n   Qutub Minars\"",
    )
    try:
        from .intel import playbook_prompt
        prompt += playbook_prompt(cfg)          # learned from watching top videos, used every post
    except Exception as e:  # noqa: BLE001
        log.warning("playbook not loaded: %s", e)
    try:
        from .retention import prompt_block
        prompt += prompt_block(cfg)             # what kept OUR viewers watching, from real watch time
    except Exception as e:  # noqa: BLE001
        log.warning("retention data not loaded: %s", e)
    if winners:
        prompt += WINNERS_BLOCK.format(winners="\n".join(
            f"- {w['views']:,} views / {w['likes']:,} likes / {w['comments']:,} comments — {w['creator']}: "
            f"{w['title'][:140]}" for w in winners[:8]))
    prompt += extra
    last_err, repeats, errors = None, [], 0

    def no_repeat(sc: dict) -> None:
        hit = repeat_of(sc, posted or [])
        if hit:
            raise Repeat(f"{hit[1]} as post {hit[0]['id']}", sc.get("topic", ""), hit[0]["topic"])

    while errors < 3 and len(repeats) < 6:
        ask = prompt
        if repeats:
            ask += ("\n\nREJECTED: these ideas repeat videos we already posted: " +
                    "; ".join(f"{a} (same as '{b}')" for a, b in repeats) +
                    ". Pick a completely different subject.")
            if len(repeats) >= 2:
                ask += (" Ignore the subjects of the proven winners and of our own best videos: "
                        "choose something that appears in none of the lists above.")
        try:
            raw = llm.complete(SYSTEM, ask, cfg.llm.max_tokens, cfg.llm.temperature)
            script = _validate(_extract_json(raw))
            no_repeat(script)                   # before the slower polish and fact-check passes
            script["format"] = fmt["id"]
            if series_part:
                script["series_part"] = series_part
            if not language_ok(cfg, script):
                raise ValueError(f"script is not in {cfg.channel.language}")
            if cfg.llm.get("polish_pass", True):
                script = polish(cfg, llm, script)
                script = fact_check(cfg, llm, script)
            wps = 2.9 if str(cfg.channel.get('language', '')).lower().startswith(('hi', 'hinglish')) else 2.5
            script = finish_last_line(cfg, llm, enforce_length(llm, script, int(seconds * wps), cfg))
            no_repeat(script)                   # the rewrites may have changed the wording
            return script
        except Repeat as e:
            last_err = e
            repeats.append((e.topic, e.earlier))
            log.warning("REPEAT blocked: '%s' is the %s ('%s')", e.topic, e, e.earlier)
        except Exception as e:  # noqa: BLE001
            last_err = e
            errors += 1
            log.warning("writer attempt %d failed: %s", errors, e)
    raise RuntimeError(f"Script generation failed: {last_err}")


POLISH = """You are a ruthless short-form editor whose videos average 90%+ retention.
Score this script 1-10 on: hook strength, curiosity loops, escalation, humour/personality,
payoff, loop ending, accuracy. Then REWRITE it so every score is 9+:
- The first sentence must stop the scroll within 1.5 seconds: max 9 words, mid-action, the most
  shocking true fact first (no context, no question answerable with 'no').
- Scene 1's visual_query must be the most striking shot of the whole topic, close and in motion.
- hook_text: 2-4 on-screen words with a number, an extreme or a contradiction.
- Every scene must make the viewer need the next one; cut anything that doesn't.
- Make it sound like a witty human storyteller, not an AI. Kill clichés and filler.
- Keep the GUESS line (topic-specific either/or + send-to-a-specific-friend nudge) around 70-80%
  through, and keep the PAYOFF as the very last line (no recap or goodbye after it).
- Make it sound spoken: commas over periods for flowing thoughts, a natural aside or two, varied
  rhythm. Keep each scene's "delivery" tag (or "") and the "share_text" field. Then the final line must loop smoothly into the first line, and still be a complete sentence that ends in . ! or ?
- Remove or soften any claim that is not certainly true.
- visual_query/alt_query: 1-3 word concrete nouns a stock library would tag (what is literally on
  screen), always on this video's subject; keep visual_topic.
- LANGUAGE (must stay exactly this): {language_rule}
Keep the same JSON schema and a similar length. Return only the rewritten JSON.

SCRIPT:
{script}"""


HINGLISH_MARKERS = set("hai hain ka ki ke ko nahi nahin kya toh to mein me aur ye yeh woh wo jo se tha thi the "
                       "hota hoti karo kar karta karte tum aap apna apni bhi sirf ek bahut kyun kaise agar "
                       "socho yaar matlab lekin par hi jab tab ab".split())


def language_ok(cfg, script: dict) -> bool:
    """For Hinglish engines: reject scripts that came back in plain English."""
    if cfg.channel.language not in ("hinglish",):
        return True
    words = re.findall(r"[a-zA-Z']+", " ".join(sc["narration"] for sc in script["scenes"]).lower())
    ratio = sum(w in HINGLISH_MARKERS for w in words) / max(len(words), 1)
    return ratio >= 0.12


def _lang_rule(cfg) -> str:
    ch = cfg.channel
    return ch.get("language_rule") or LANG_RULES.get(ch.language, LANG_RULES["en"])


def _words(script: dict) -> int:
    return sum(len(sc["narration"].split()) for sc in script["scenes"])


ENDS = re.compile(r"[.!?।…][\"'”’)]*\s*$")          # what the pre-upload checker (qa.py) accepts


def finish_last_line(cfg, llm: "LLM", script: dict) -> dict:
    """A last line that stops halfway gets the whole reel blocked by the pre-upload checker, after the
    slow voice and render steps. Complete it here; if the AI can't, cut back to the last full sentence."""
    last = script["scenes"][-1]
    text = last["narration"].strip()
    if ENDS.search(text):
        return script
    for _ in range(2):
        try:
            raw = llm.complete(SYSTEM, (
                "The last line of this short-video script stops halfway. Rewrite ONLY that line as one complete, "
                "natural sentence ending in . ! or ? Use only facts already in the script, add no new claim, keep "
                f"the same language and style ({_lang_rule(cfg)}) and at most {len(text.split()) + 8} words. "
                'Return only JSON: {"line": "..."}\n\nSCRIPT:\n'
                + "\n".join(s["narration"] for s in script["scenes"])), 400, 0.3)
            line = re.sub(r"\[[^\]]{1,30}\]", "", str(_extract_json(raw).get("line", ""))).strip()
            if re.search(r"[.!?।][\"'”’)]*$", line) and not line.endswith("...") and 3 <= len(line.split()) <= len(text.split()) + 12:
                log.info("last line completed: %s  →  %s", text[-70:], line[-90:])
                last["narration"] = line
                return script
        except Exception as e:  # noqa: BLE001
            log.warning("completing the last line failed: %s", e)
    whole = re.match(r"(.*[.!?।])\s", text + " ", re.S)
    if whole and len(whole.group(1).split()) >= 3:
        last["narration"] = whole.group(1).strip()
    elif len(script["scenes"]) > 4 and ENDS.search(script["scenes"][-2]["narration"].strip()):
        script["scenes"].pop()
    return script


def enforce_length(llm: "LLM", script: dict, max_words: int, cfg=None) -> dict:
    """Scripts that run long get tightened (keeps hook, payoff, engagement and loop lines)."""
    for attempt in range(2):
        n = _words(script)
        if n <= max_words * 1.1:
            return script
        log.info("script is %d words (limit %d) — tightening", n, max_words)
        try:
            raw = llm.complete(SYSTEM, (
                f"This short-video script is {n} words; it must be at most {max_words} words "
                "(HARD limit, count them). Cut words, not ideas: keep the hook, the strongest "
                "escalation beats, the guess line and the payoff as the last line; merge "
                "or drop the weakest middle beats. The first sentence (the hook) must stay max 9 "
                "words, starting mid-action on the most shocking fact. Keep the same language and style ("
                + (_lang_rule(cfg) if cfg is not None else "same as the input") + "), each scene's "
                "'delivery' tag and the share_text. Keep the same JSON schema. Return only JSON.\n\n"
                + json.dumps(script, ensure_ascii=False)), 4000, 0.4)
            shorter = _validate(_extract_json(raw))
            shorter["format"] = script["format"]
            for k in ("series_part", "series_id"):
                if k in script:
                    shorter[k] = script[k]
            if _words(shorter) < n and (cfg is None or language_ok(cfg, shorter)):
                script = shorter
        except Exception as e:  # noqa: BLE001
            log.warning("tightening failed (%s)", e)
    if _words(script) <= max_words * 1.1:
        return script
    # deterministic fallback: drop middle scenes (never the first two or last two)
    log.info("still %d words — dropping weakest middle scenes", _words(script))
    sc = list(script["scenes"])
    while sum(len(x["narration"].split()) for x in sc) > max_words * 1.1 and len(sc) > 4:
        sc.pop(len(sc) // 2)
    script["scenes"] = sc
    return script


SERIES_PART1 = """

TWO-PART SERIES — THIS IS PART 1:
Pick a topic big enough for two videos. Build the story up to its most gripping unanswered
question and STOP right there: do not reveal the answer/payoff. The final scene is the cliffhanger
plus a short, natural line sending viewers to part 2, e.g. "Part 2 mein asli raaz — follow karo
taaki miss na ho" (Hindi/Hinglish) or "Part 2 drops next — follow so you don't miss it" (English).
No loop ending for this part. Title ends with " (Part 1)". The engagement line asks viewers to
guess the answer in the comments. hook_text works as usual.
"""

SERIES_POLISH_1 = """
This script is PART 1 of a two-part series: keep the unrevealed cliffhanger ending and the
line sending viewers to part 2. Do not add a loop ending and do not reveal the payoff.
"""

SERIES_POLISH_2 = """
This script is PART 2 of a two-part series: keep the one-line recap at the start, the payoff
and the mention that part 1 is on the profile.
"""


def _check_part(script: dict) -> None:
    """Reject broken series scripts: too few scenes, a scene cut off mid-sentence, a repeated scene."""
    sc = [x["narration"].strip() for x in script["scenes"]]
    if len(sc) < 5:
        raise ValueError(f"only {len(sc)} scenes")
    if any(t.endswith(("...", "…")) for t in sc[:-1]):
        raise ValueError("a scene is cut off mid-sentence")
    if len(set(t[:40] for t in sc)) < len(sc):
        raise ValueError("a scene is repeated")


def write_part2(cfg, llm: "LLM", fmt: dict, part1: dict) -> dict:
    """The second half of a two-part story: quick recap hook, then the payoff part 1 held back."""
    seconds = int(fmt.get("seconds") or cfg.render.get("target_short_seconds", 34))
    prompt = (
        "Write PART 2 of this two-part short-video series. Part 1 (below) ended on a cliffhanger "
        "without revealing the answer.\n"
        "- Scene 1 is the hook: one punchy recap line of the cliffhanger question (max 9 words, "
        "mid-action), so new viewers are hooked too.\n"
        "- Then escalate fast and REVEAL the full, true payoff part 1 held back, plus one extra "
        "surprising detail.\n"
        "- Mention once, naturally, that part 1 is on the profile.\n"
        "- Near the end ask viewers to guess (either/or) in the comments, then make the payoff the very last line, looping into the first line.\n"
        f"- Same language and style ({_lang_rule(cfg)}), {int(seconds * 2.2)}-{int(seconds * 2.5)} "
        "words, 6-9 scenes, same JSON schema as part 1, each scene with visual_query, delivery tag "
        "and the share_text field. Scene 1's visual_query is the most striking shot of the payoff.\n"
        "- Title is the same story ending with \" (Part 2)\"; fresh hook_text.\n"
        "Return only JSON.\n\nPART 1:\n" + json.dumps(part1, ensure_ascii=False))
    last_err = None
    for attempt in range(3):
        try:
            raw = llm.complete(SYSTEM, prompt, cfg.llm.max_tokens, cfg.llm.temperature)
            script = _validate(_extract_json(raw))
            script["format"] = part1["format"]
            script["series_part"] = 2
            if not language_ok(cfg, script):
                raise ValueError(f"part 2 is not in {cfg.channel.language}")
            if cfg.llm.get("polish_pass", True):
                script = polish(cfg, llm, script)
                script = fact_check(cfg, llm, script)
            _check_part(script)
            if "(Part 2)" not in script["title"]:
                script["title"] = script["title"].replace("(Part 1)", "").strip() + " (Part 2)"
            wps = 2.9 if str(cfg.channel.get('language', '')).lower().startswith(('hi', 'hinglish')) else 2.5
            return finish_last_line(cfg, llm, enforce_length(llm, script, int(seconds * wps), cfg))
        except Exception as e:  # noqa: BLE001
            last_err = e
            log.warning("part 2 attempt %d failed: %s", attempt + 1, e)
    raise RuntimeError(f"Part 2 generation failed: {last_err}")


FACT_CHECK = """You are a strict science fact-checker for a facts channel. Check EVERY factual claim in
this short-video script (narration, title, hook_text, description, pinned comment).
- Fix anything false or overstated. Absolute words ("never", "zero", "doesn't produce at all",
  "only", "always", "100%") must be softened unless they are certainly true
  (e.g. "makes almost no thyroid hormone", not "makes no hormone").
- Numbers must be correct or rounded honestly ("about", "lagbhag").
- Keep the same language, style, length, scene count, delivery tags and JSON schema; change only
  the words that are wrong. If everything is correct, return it unchanged.
Return only the JSON.

SCRIPT:
{script}"""


def fact_check(cfg, llm: "LLM", script: dict) -> dict:
    """Second, separate pass that only checks facts (a collab partner caught an overstated claim)."""
    if not cfg.llm.get("fact_check", True):
        return script
    try:
        raw = llm.complete(SYSTEM, FACT_CHECK.format(script=json.dumps(script, ensure_ascii=False)),
                           cfg.llm.max_tokens, 0.2)
        checked = _validate(_extract_json(raw))
        for k in ("format", "series_part", "series_id"):
            if k in script:
                checked[k] = script[k]
        if not language_ok(cfg, checked) or len(checked["scenes"]) < len(script["scenes"]) - 1:
            log.warning("fact-check output rejected (language/scene count) — keeping original")
            return script
        before = [x["narration"] for x in script["scenes"]]
        after = [x["narration"] for x in checked["scenes"]]
        for b, a in zip(before, after):
            if a != b:
                log.info("FACT-CHECK fixed: %s  →  %s", b[:90], a[:90])
        return checked
    except Exception as e:  # noqa: BLE001
        log.warning("fact-check failed (%s) — keeping script", e)
        return script


def polish(cfg, llm: "LLM", script: dict) -> dict:
    try:
        prompt = POLISH.format(script=json.dumps(script, ensure_ascii=False),
                               language_rule=_lang_rule(cfg))
        if script.get("series_part") == 1:
            prompt += SERIES_POLISH_1
        elif script.get("series_part") == 2:
            prompt += SERIES_POLISH_2
        raw = llm.complete(SYSTEM, prompt, cfg.llm.max_tokens, 0.5)
        better = _validate(_extract_json(raw))
        better["format"] = script["format"]
        for k in ("series_part", "series_id"):
            if k in script:
                better[k] = script[k]
        if not language_ok(cfg, better):
            log.warning("polish pass changed the language — keeping the first draft")
            return script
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
        "share_text": "Send this to your animal-lover friend",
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


LONG_PROMPT = """CHANNEL: {name}
NICHE: {niche}
AUDIENCE: {audience}
LANGUAGE: {language_rule}

Write a {minutes}-minute YouTube deep-dive video (landscape, watched on phones AND TVs),
{min_words}-{max_words} spoken words in total, on ONE irresistible topic in the niche.
Trends you may use if one leads to a great evergreen story: {trends}
Avoid these recent topics: {recent}
NEVER cover: {avoid}

Structure for maximum average view duration:
- FIRST 10 SECONDS DECIDE EVERYTHING. Line 1 (max 14 words) drops the viewer into the single most
  shocking, specific moment or claim of the whole story, mid-action. Never open with "Imagine",
  "Have you ever", "What if", "In this video", "Welcome", "Today" or a slow scene-setting line.
  Line 2 (max 20 words) is the promise: the exact mystery/question the video will answer by the end.
- Cold open (chapter 1, ~30 seconds): that hook, the promise, one more teasing detail. No greetings.
- 5-6 more chapters, each 70-110 seconds, each with its own mini-hook, escalation and a
  cliffhanger line that pulls into the next chapter. Open loops early, close them late.
- One mid-video engagement line asking viewers to comment a specific answer.
- Retention devices throughout: the cold open makes ONE big promise that is only paid off in the
  last 30 seconds; a re-hook (new question, twist or "but here's what nobody noticed...") at least
  every 30-45 seconds; never signal the end early (no "finally", "to sum up", "in conclusion"); no
  recaps of what we already said.
- Final chapter: the biggest payoff in the last 30 seconds, then ONE short line teasing the next
  video and inviting them to subscribe, in the storyteller's own words. Nothing after that.
Same voice as our Shorts: witty, vivid, specific, conversational, accurate. Every fact must be
something you are highly confident is true.

Each chapter is split into 5-9 scenes of 1-3 sentences. visual_query = 2-4 plain English words
naming what is literally on screen. When the line is about the main subject, the query MUST contain
its exact name (e.g. "star-nosed mole digging", never "mole digging" or "animal nose"); never use
abstract queries ("fast motion", "mystery", "danger"). alt_query = a different concrete 1-3 word noun.
The title must be literally true (no exaggeration that the video does not prove).

Return JSON only:
{{
  "topic": "short topic label",
  "visual_topic": "1-2 word main subject",
  "title": "max 70 characters: searchable (names the subject) + curiosity",
  "thumbnail_text": "max 4 punchy words for the thumbnail",
  "description": "3-4 sentence SEO description",
  "tags": ["10-15 lowercase tags"],
  "pinned_comment": "a question that sparks debate",
  "music_mood": "one of: upbeat, curious, epic, calm, mysterious, playful",
  "chapters": [{{"title": "2-5 word chapter title", "scenes": [{{"narration": "...", "visual_query": "...", "alt_query": "..."}}]}}]
}}"""


COMPILATION_PROMPT = """CHANNEL: {name}
NICHE: {niche}
AUDIENCE: {audience}
LANGUAGE: {language_rule}

Write a {minutes}-minute YouTube COMPILATION video (landscape, watched on phones AND TVs),
{min_words}-{max_words} spoken words in total: a countdown of our {n} best facts, taken from these
Shorts that our viewers loved most (most-viewed first):
{facts}

Rules:
- Cold open (chapter 1, ~25 seconds): tease the 2-3 craziest facts from the list without revealing
  them, and promise that #1 will blow their mind. No greetings, no "in this video".
- Then one chapter per fact, counting DOWN to #1 (save the most surprising for last). Each fact
  chapter is 50-75 seconds: open with a hook line, retell the fact, then ADD new depth the Short
  had no time for (how scientists found out, a vivid comparison, a surprising side detail). End
  each chapter with a one-line bridge that makes viewers want the next number.
- Halfway: one line asking viewers to comment which fact surprised them most so far.
- Final chapter: #1, then ask which number was their favourite and invite them to subscribe,
  in the storyteller's own words.
- Fresh wording: never copy the Shorts' lines. Every fact must be true; soften anything that is
  not certain ("about", "lagbhag", "almost").
- Same voice as our Shorts: witty, vivid, specific, conversational.

Each chapter is split into 5-9 scenes of 1-3 sentences. visual_query = 1-3 plain English words
naming what is literally on screen (concrete nouns a stock library would tag, always about THAT
chapter's subject); alt_query = a different 1-2 word concrete noun.

Return JSON only:
{{
  "topic": "short topic label (e.g. 'Top {n} mind-blowing facts')",
  "visual_topic": "1-2 word main subject",
  "title": "max 70 characters: '{n} ...' countdown title, searchable + curiosity",
  "thumbnail_text": "max 4 punchy words for the thumbnail",
  "description": "3-4 sentence SEO description naming several of the subjects",
  "tags": ["10-15 lowercase tags"],
  "pinned_comment": "a question asking which fact surprised them most",
  "music_mood": "one of: upbeat, curious, epic, calm, mysterious, playful",
  "chapters": [{{"title": "2-5 word chapter title (e.g. '#7 Glass frog')", "scenes": [{{"narration": "...", "visual_query": "...", "alt_query": "..."}}]}}]
}}"""


def write_compilation(cfg, llm: "LLM", best: list[dict]) -> dict:
    """Weekly countdown built from our own best-performing Shorts (watch hours for YPP)."""
    ch = cfg.channel
    minutes = int(cfg.get("long_video", {}).get("minutes", 9))
    facts = "\n".join(
        f"- {b['topic']} — \"{b['title']}\" ({b['views']:,} views). Short said: {b['gist'][:300]}" for b in best)
    prompt = COMPILATION_PROMPT.format(
        name=ch.name, niche=ch.niche.strip(), audience=ch.audience,
        language_rule=ch.get("language_rule") or LANG_RULES.get(ch.language, LANG_RULES["en"]),
        minutes=minutes, min_words=int(minutes * 60 * 2.2), max_words=int(minutes * 60 * 2.5),
        n=len(best), facts=facts)
    last = None
    for attempt in range(3):
        try:
            data = _extract_json(llm.complete(SYSTEM, prompt, 16000, 0.8))
            chapters = [c for c in data.get("chapters", []) if c.get("scenes")]
            if len(chapters) < len(best) - 1:
                raise ValueError(f"only {len(chapters)} chapters for {len(best)} facts")
            for c in chapters:
                c["scenes"] = [sc for sc in c["scenes"] if sc.get("narration", "").strip()]
                for sc in c["scenes"]:
                    sc["visual_query"] = (sc.get("visual_query") or data.get("visual_topic", "")).strip()[:60]
            data["chapters"] = chapters
            data["title"] = data["title"].strip()[:100]
            data["tags"] = [t.strip("#").strip() for t in data.get("tags", [])][:20]
            data.setdefault("music_mood", "curious")
            data["compilation_of"] = [b["id"] for b in best]
            return data
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("compilation writer attempt %d failed: %s", attempt + 1, e)
    raise RuntimeError(f"Compilation script failed: {last}")


LONG_CATEGORIES = {
    "mystery": "A real, famous or little-known MYSTERY (strange places, disappearances, unexplained "
               "events, lost treasures). Lay out the evidence and the theories honestly; never state "
               "the supernatural as fact; nothing religious.",
    "facts": "A deep, surprising FACTS video on one fascinating subject (nature, space, the body, "
             "engineering) with facts most people have never heard.",
    "history": "A gripping TRUE HISTORY story (an event, a person, an empire, a turning point), told "
               "like a thriller.",
    "scary": "An ORIGINAL SCARY STORY (fiction, clearly told as a story from the first line). Creepy "
             "atmosphere, dread and a twist; no gore, no religion, nothing that mocks real people; "
             "fine for teenagers.",
    "food": "The surprising history, science or culture behind a famous FOOD or dish (India or the "
            "world): where it came from, how it spread, what makes it special.",
    "culture": "A fascinating CULTURE story: an unusual tradition, festival, way of life or "
               "custom somewhere in the world (respectful, non-religious, nothing political).",
    "spy": "A TRUE SPY / espionage story from history: real operations, double agents, gadgets and "
           "the moment it all nearly went wrong.",
    "world": "An incredible TRUE WORLD STORY: survival against the odds, an impossible rescue, a "
             "record, a bizarre coincidence or heist.",
    "brands": "A BRAND / BUSINESS STORY: how a famous company or product (Indian or global) began, "
              "nearly failed and became huge. Accurate numbers, no promotion, nothing political.",
    "heists": "A famous HEIST, CON or SCAM told like a thriller: the plan, the trick, how it unravelled. "
              "No violence, no glorifying, real facts only.",
    "lost_places": "LOST PLACES: an abandoned town, a sunken city, a forgotten wonder or ancient "
                   "engineering marvel and the story of what happened there (non-religious).",
    "disasters": "A DISASTER EXPLAINED: why a bridge, dam, ship, building or machine failed, minute by "
                 "minute, and what engineers learned. Respectful to victims, no graphic detail.",
    "space": "A SPACE MYSTERY: black holes, strange signals, missing missions, alien-planet puzzles; "
             "real science, speculation clearly labelled.",
    "inventions": "AN INVENTION STORY: the surprising, accidental or dramatic story behind something "
                  "everyone uses.",
    "strange_laws": "STRANGE LAWS & PLACES: the world's weirdest rules, countries and towns, and the "
                    "real reasons behind them (nothing political).",
    "games": "A REVIEW of a famous, currently popular video game: what it is, story/premise "
             "(no big spoilers), gameplay, what's great, what's not, who should play it, final "
             "verdict out of 10. Use ONLY the facts in RESEARCH below (release date, platforms, "
             "price, studio); do not invent details.",
}

SERIES_PROMPT = """

THIS VIDEO IS EPISODE {ep} OF {total} OF OUR SUSPENSE SERIES (fiction, clearly a story).
{series_block}
- Episode {ep} must stand on its own (a 2-sentence recap of earlier episodes at the start of chapter 1
  if ep > 1) and end on a strong cliffhanger{last_note}.
- Title format: "<series title> | Episode {ep}" (keep the series title identical every episode),
  written in the channel's language and script style (Hinglish in Roman letters for Hindi channels).
- Also return "series_title", "premise" (1-2 sentences, the whole story's setup) and
  "episode_summary" (3-4 sentences: what happened in THIS episode, for writing the next one).
No gore, no religion; suspense and mystery, fine for teenagers.
"""


def web_research(llm: "LLM", question: str) -> str:
    """Fresh facts from Google Search (Gemini grounding) for topics that change, like new games."""
    if getattr(llm, "provider", "") != "gemini":
        return ""
    for key in llm.keys:
        try:
            r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
                              params={"key": key}, timeout=120, json={
                                  "contents": [{"role": "user", "parts": [{"text": question}]}],
                                  "tools": [{"google_search": {}}],
                                  "generationConfig": {"temperature": 0.2}})
            if r.status_code < 400:
                parts = r.json()["candidates"][0]["content"]["parts"]
                return "\n".join(p.get("text", "") for p in parts).strip()[:6000]
            log.warning("web research HTTP %s: %s", r.status_code, r.text[:200])
        except Exception as e:  # noqa: BLE001
            log.warning("web research failed: %s", e)
    return ""


LONG_EDITOR = """You are the senior editor of a YouTube channel. Review this long-video script and fix it.
CATEGORY THE VIDEO MUST BELONG TO: {category}

Check and FIX:
1. HOOK: the first 2 narration lines are the first ~10 seconds. Line 1 (max 14 words) must be the most
   shocking, specific moment or claim, mid-action - no "Imagine", "Have you ever", "What if", scene-
   setting or greetings. Line 2 states the exact promise/question answered at the end. Rewrite them if weak.
2. TITLE: must be literally true and match what the video proves; max 70 characters; names the subject.
3. FACTS: correct anything false or overstated in narration, title and description.
4. VISUALS: every visual_query is 2-4 concrete words a stock library would tag; lines about the main
   subject must contain its exact name; replace abstract or wrong queries.
5. Boring or repetitive lines: tighten them; keep the same chapters, scene count and JSON schema.

Then judge CATEGORY FIT honestly: does this topic genuinely belong to the category above?
Be fair: a topic fits when a typical viewer of that category would happily click it (e.g. a real
historical event fits "history"; a true creepy event or legend fits "scary").
Return JSON only: {{"category_fit": true|false, "category_reason": "one short sentence",
"hook_score": 1-10, "script": <the fixed full script JSON>}}

SCRIPT:
{script}"""

BAD_OPENERS = ("imagine", "have you ever", "what if", "in this video", "welcome", "today", "hello", "hey ",
               "socho", "kya aapne kabhi", "namaste", "aaj hum", "doston", "दोस्तों", "सोचो", "नमस्ते")


def _hook_problem(data: dict) -> str | None:
    scenes = [sc for c in data.get("chapters", []) for sc in c.get("scenes", [])]
    if not scenes:
        return "no scenes"
    first = scenes[0].get("narration", "").strip()
    if first.lower().startswith(BAD_OPENERS):
        return f"weak opener: {first[:60]}"
    if len(re.findall(r"\w+", first)) > 22:
        return f"first line too long ({len(first.split())} words)"
    return None


def _edit_longform(llm: "LLM", data: dict, category_brief: str, strict_ok: bool = False) -> dict:
    try:
        out = _extract_json(llm.complete(SYSTEM, LONG_EDITOR.format(
            category=category_brief, script=json.dumps(data, ensure_ascii=False)), 16000, 0.4))
    except Exception as e:  # noqa: BLE001  (editor unavailable: keep the draft, the hook check still applies)
        log.warning("long-form editor skipped: %s", e)
        return data
    fixed = out.get("script") or {}
    if out.get("category_fit") is False and not strict_ok:
        raise ValueError(f"editor: '{data.get('topic')}' does not fit the category — {out.get('category_reason', '')}")
    chapters = [c for c in fixed.get("chapters", []) if c.get("scenes")]
    if len(chapters) >= len(data["chapters"]) - 1 and fixed.get("title"):
        for k in ("chapters", "title", "description", "thumbnail_text", "pinned_comment"):
            if fixed.get(k):
                data[k] = chapters if k == "chapters" else fixed[k]
    log.info("long-form editor: hook %s/10, category fit %s", out.get("hook_score"), out.get("category_fit"))
    return data


def write_longform(cfg, llm: "LLM", trends: list[dict], recent_topics: list[str],
                   category: str | None = None, series: dict | None = None,
                   yt_token: str | None = None, posted: list | None = None) -> dict:
    ch = cfg.channel
    minutes = int(cfg.get("long_video", {}).get("minutes", 9))
    prompt = LONG_PROMPT.format(
        name=ch.name, niche=ch.niche.strip(), audience=ch.audience,
        language_rule=ch.get("language_rule") or LANG_RULES.get(ch.language, LANG_RULES["en"]),
        minutes=minutes, min_words=int(minutes * 60 * 2.2), max_words=int(minutes * 60 * 2.5),
        trends="; ".join(t["title"] for t in trends[:15]) or "none",
        recent="; ".join(recent_topics[:30]) or "none",
        avoid="; ".join(cfg.safety.avoid_topics))
    if series:
        prompt = prompt.replace("on ONE irresistible topic in the niche.", "as one episode of a suspense story series.")
        prev = "\n".join(f"  Episode {e['ep']}: {e['summary']}" for e in series.get("episodes", []))
        block = (f'Series title: "{series["title"]}"\nPremise: {series["premise"]}\nSo far:\n{prev}'
                 if series.get("title") else "Start a NEW original suspense story (invent the title and premise).")
        prompt += SERIES_PROMPT.format(ep=series["ep"], total=series["total"], series_block=block,
                                       last_note=" — except this is the FINAL episode: resolve every mystery with a "
                                       "satisfying twist ending" if series["ep"] == series["total"] else "")
    elif category:
        prompt = prompt.replace("on ONE irresistible topic in the niche.",
                                f"on ONE irresistible topic in this category: {LONG_CATEGORIES[category]}")
        if category == "games":
            facts = web_research(llm, "Which video games are the most popular and talked-about right now "
                                 "(released or updated in the last 2 months)? Pick ONE famous one and give: "
                                 "exact title, studio, release date, platforms, price, genre, premise, what "
                                 "critics praise and criticise, review scores. Cite facts only.")
            if not facts:
                raise RuntimeError("game review needs live web research, which failed — skipping")
            prompt += "\n\nRESEARCH (only use these facts about the game):\n" + facts + "\n"
        from .scout import prompt_block as scout_block
        prompt += scout_block(cfg, yt_token, category)
    last = None
    rejected = []
    for attempt in range(3):
        try:
            data = _extract_json(llm.complete(SYSTEM, prompt, 16000, 0.85))
            chapters = [c for c in data.get("chapters", []) if c.get("scenes")]
            if len(chapters) < 4:
                raise ValueError("too few chapters")
            for c in chapters:
                c["scenes"] = [sc for sc in c["scenes"] if sc.get("narration", "").strip()]
                for sc in c["scenes"]:
                    sc["visual_query"] = (sc.get("visual_query") or data.get("visual_topic", "")).strip()[:60]
            data["chapters"] = chapters
            data["title"] = data["title"].strip()[:100]
            data["tags"] = [t.strip("#").strip() for t in data.get("tags", [])][:20]
            data.setdefault("music_mood", "curious")
            brief = (LONG_CATEGORIES.get(category, "") if category else "") or \
                ("an original suspense story episode" if series else "the channel niche")
            data = _edit_longform(llm, data, brief, strict_ok=attempt == 2)   # last try: keep the fixed script
            for c in data["chapters"]:
                c["scenes"] = [sc for sc in c["scenes"] if sc.get("narration", "").strip()]
            hp = _hook_problem(data)
            if hp:
                prompt += f"\nYOUR LAST OPENING WAS REJECTED ({hp}). Start mid-action with the most shocking line.\n"
                raise ValueError(hp)
            if posted and not series:
                hit = repeat_of({"topic": data.get("topic", ""), "visual_topic": data.get("visual_topic", "")}, posted)
                if hit:
                    rejected.append(data.get("topic", ""))
                    prompt += f"\nALREADY COVERED, pick something else: {data.get('topic')} (same as our post '{hit[0]['title']}')\n"
                    raise ValueError(f"repeat of post {hit[0]['id']}")
            return data
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("long-form writer attempt %d failed: %s", attempt + 1, e)
            if "does not fit the category" in str(e):
                prompt += f"\nEDITOR REJECTED YOUR TOPIC: {e}. Pick a topic that clearly belongs to the category.\n"
    raise RuntimeError(f"Long-form script failed: {last}")
