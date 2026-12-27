"""What the 27 Dec 2026 competitor study taught us, turned into rules the engines follow.

Two parts:
1. prompt_block(): evidence + rules added to the normal Shorts prompt and the long-video prompt.
2. "Deep Shorts": one Hinglish Short a day of about 2:10 on one theme (how big machines and
   structures work). The structure is CHECKED IN CODE (structure_problems), because asking an AI
   for a structure is not the same as getting it.

Switch everything off with  learnings.enabled: false  in config.yaml: the engines then behave
exactly as before.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import Config, _merge
from .dedupe import subject

log = logging.getLogger(__name__)

BEATS = ("hook", "question", "wrong_belief", "villain", "answer", "twist", "final", "cta")
WPS = 2.85              # measured on our own posted Hinglish Shorts (median 2.87 words a second)
GREETINGS = ("hello", "hi ", "hey", "namaste", "doston", "dosto", "aaj hum", "welcome", "in this video",
             "is video mein")


def settings(cfg) -> dict:
    return cfg.get("learnings") or {}


def enabled(cfg) -> bool:
    return bool(settings(cfg).get("enabled"))


def load(cfg) -> dict:
    """The newest competitor study in data/research ({} when there is none)."""
    files = sorted((Path(cfg["paths"]["data_dir"]) / "research").glob("competitor-*.json"))
    if not files:
        return {}
    try:
        return json.loads(files[-1].read_text(encoding="utf-8"))
    except ValueError as e:
        log.warning("competitor study unreadable (%s)", e)
        return {}


def _hindi(cfg) -> bool:
    return str(cfg["channel"].get("language", "")).startswith("hi")


def _proof(data: dict, key: str) -> str:
    return "\n".join(f"- {t}: {v:,} views, {s // 60}:{s % 60:02d} long"
                     for t, v, s in (data.get("proof") or {}).get(key, []))


HOOK_RULES = """- FRAME ONE shows the danger or the object itself. No title card, no scenery, no greeting.
- The first 10 seconds hold ONE concrete number and ONE question that sounds impossible.
- Never give the full answer in the first half. A viewer who has the answer leaves.
- Every script needs one exact thing people recognise from their own life (a lift, a train, a
  cooker, a toilet door), not a rare animal or a distant planet."""

SHORT_HI = """
COMPETITOR LESSONS ({date}, measured, not opinion). Where these clash with anything above, follow these:
{rules}
- Best lanes for this short format: (a) a home belief tested ("sach ya jhooth?"), never medical and
  never religious; (b) what is really inside an everyday object. At most one animal or space video
  in every five.
- Finish the last sentence completely. Never stop mid-sentence to force a loop.
"""

SHORT_EN = """
COMPETITOR LESSONS ({date}, measured, not opinion). Where these clash with anything above, follow these:
{rules}
- Best lanes: (a) the hidden reason behind an everyday object; (b) a true moment about one person
  that starts in the middle of the action, with the reason revealed second.
- Finish the last sentence completely. Never stop mid-sentence to force a loop.
Proof of demand (learn the KIND of question, never reuse the subject or the wording):
{proof}
"""

LONG = """

COMPETITOR LESSONS ({date}). Channels with under 15,000 subscribers broke out with long videos that do this:
- They open INSIDE a scene: one named or clearly described person, one place, one small physical
  detail (a coin, a watch, a torn page). Not a summary of the topic.
- One small detail planted early turns out to matter near the end.
- When the subject is a mystery, they give the real answer or say plainly what is still unknown.
- Spy and crime stories must be documented cases with real names, places and years that you are sure
  of. If you cannot name them, choose another story. Never India-Pakistan.
Proof of demand (learn the kind of story, never copy one):
{proof}
"""


def prompt_block(cfg, kind: str = "short") -> str:
    if not enabled(cfg):
        return ""
    data = load(cfg)
    if not data:
        return ""
    hi = _hindi(cfg)
    if kind == "long":
        return LONG.format(date=data["date"], proof=_proof(data, "long_hi" if hi else "long_en"))
    return (SHORT_HI if hi else SHORT_EN).format(date=data["date"], rules=HOOK_RULES,
                                                 proof=_proof(data, "short_en"))


# ───────────────────────── deep Shorts ─────────────────────────

def deep_due(cfg, tracker, now: datetime | None = None) -> bool:
    """True when today's one deep Short has not been made yet and its time of day has come."""
    d = settings(cfg).get("deep_short") or {}
    if not enabled(cfg) or not d.get("enabled") or cfg.get("platform") not in (d.get("engines") or []):
        return False
    tz = ZoneInfo(cfg["channel"].get("timezone", "Asia/Kolkata"))
    now = now or datetime.now(tz)
    if now.strftime("%H:%M") < str(d.get("not_before", "00:00")):
        return False
    made = 0
    for (ts,) in tracker.db.execute(
            "SELECT created_at FROM posts WHERE kind='short' AND format=? AND platform=? "
            "AND status IN ('posted','partial','awaiting approval','rejected by owner')", (d["format"]["id"], cfg["platform"])):
        made += datetime.fromisoformat(ts).astimezone(tz).date() == now.date()
    return made < int(d.get("per_day", 1))


def deep_config(cfg) -> Config:
    """The engine's config with the deep Short's own length, pace, ending and destinations."""
    d = settings(cfg)["deep_short"]
    c = Config(_merge(dict(cfg), d.get("overrides") or {}))
    c["platform"] = cfg["platform"]
    return c


def next_brief(data: dict, posted: list[dict]) -> dict | None:
    """The first fact-checked brief that none of our posts has covered (None = bank used up)."""
    used = {(p.get("script") or {}).get("brief_id") for p in posted}
    seen = [subject(f"{p.get('topic') or ''} {p.get('title') or ''}") for p in posted]
    for b in data.get("deep_briefs", []):
        s = subject(b["question"])
        if b["id"] not in used and not any(len(s & old) >= 2 for old in seen):
            return b
    return None


def _numbers(text: str) -> set[float]:
    return {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}


def stray_numbers(script: dict, brief: dict) -> list[str]:
    """Numbers the script states that are not in the checked brief (small counts up to 10 are fine)."""
    said = _numbers(" ".join([s["narration"] for s in script["scenes"]] + [script["title"], script.get("hook_text", "")]))
    known = _numbers(" ".join(map(str, brief.values())))
    return [f"{n:g}" for n in sorted(said - known) if n > 10]


def _finished(text: str) -> bool:
    t = text.strip().rstrip("\"'”’)")
    return bool(re.search(r"[.!?।]$", t)) and not t.endswith(("...", "…"))


def clean_ending(cfg, script: dict) -> dict:
    """55 of our first 70 Shorts stopped in the middle of a sentence (the old 'loop' ending). Cut the
    script back to its last finished sentence. Part 1 cliffhangers are left alone."""
    if not enabled(cfg) or script.get("series_part") == 1:
        return script
    sc = [dict(s) for s in script["scenes"]]
    while len(sc) > 3 and not _finished(sc[-1]["narration"]):
        text = sc[-1]["narration"].strip().rstrip(".…")
        m = list(re.finditer(r"[.!?।](?=\s)", text))
        if m and len(text[:m[-1].end()].split()) >= 4:
            sc[-1]["narration"] = text[:m[-1].end()]
        else:
            sc.pop()
    if not _finished(sc[-1]["narration"]):
        sc[-1]["narration"] = sc[-1]["narration"].strip().rstrip(" .,…") + "."
    if sc != script["scenes"]:
        log.info("unfinished last line removed; now ends: %s", sc[-1]["narration"][-80:])
    return {**script, "scenes": sc}


DEEP = """You write ONE vertical YouTube Short of about {seconds} seconds for {name}.
LANGUAGE (every narration line): {language_rule}

THEME, always: how big machines and structures that Indians see every day really work (trains, metro,
bridges, lifts, dams, planes, ships, buildings, roads, power lines). One question, explained properly.

WHY THIS FORMAT: a Hindi channel that began in September 2026 passed 380 million views with it.
Proof of demand:
{proof}
Study the KIND of question. Do not reuse these subjects, their wording or their examples.

TODAY'S QUESTION AND ITS CHECKED FACTS. Build the whole script from these. Do not add any other number,
part name, cause or claim, and do not change what they say:
- Question: {question}
- Opening fact: {opening_fact}
- First answer: {first_answer}
- Comparison from home: {home_comparison}
- Second danger: {second_danger}
- Final answer: {final_answer}

Subjects already posted, do not repeat: {recent}
Never cover: {avoid}

STRUCTURE. Tag every scene with "beat". The beats come in exactly this order:
1. hook (1-2 scenes): the impossible situation, mid-action, with the NUMBER from the opening
   fact. No greeting. Never say here that people are safe or how it ends.
2. question (1 scene): the impossible question, ending in "?". It must land within the first {q_words} words.
3. wrong_belief (2-3 scenes): what most people think, and the simple reason it cannot be right.
4. villain (1-2 scenes): name the real enemy: a force, pressure, heat, friction, wind or weight.
5. answer (6-9 scenes): the engineering answer, step by step, compared with ONE thing at home the
   viewer can picture (a bucket, an umbrella, a cycle brake). Start it after {a_pct}% of the words.
6. twist (2-3 scenes): "par asli khatra ab aata hai": a second, worse danger that the first answer does
   NOT solve. It starts between {t_lo}% and {t_hi}% of the words.
7. final (3-4 scenes): how the second danger is solved. The last big reveal.
8. cta (1 scene, max 14 words): a natural line asking them to subscribe for the next one.

RULES
- {min_words}-{max_words} spoken words in {min_scenes}-{max_scenes} scenes. One sentence per scene, 10-22 words, so the
  picture changes every few seconds.
- ACCURACY FIRST: explain the checked facts in more words, slowly and vividly; never invent. Write numbers as
  digits. Use "lagbhag" for rounded ones. Give the real name of a part once, then explain it simply.
- No deaths, accidents by name, politics, religion or brands.
- Speak like a friend who is an engineer. No "Did you know", no lists read aloud, no recap.
- Every sentence is complete. Every scene ends with a full stop or "?", never with "...".
- visual_query: 1-3 plain English words for what is literally on screen, as a stock library would tag it
  ("elevator shaft", "bridge construction"). Scene 1 is the most dramatic real shot of the subject.
  alt_query: a different, simpler 1-2 word noun.

Return JSON only:
{{"topic": "short English label", "visual_topic": "1-2 word main subject",
"title": "max 70 characters, Roman Hinglish: the question itself, with its number",
"hook_text": "2-4 words for the first frame, with the number", "share_text": "",
"scenes": [{{"beat": "hook", "narration": "...", "visual_query": "...", "alt_query": "...", "delivery": ""}}],
"description": "2-3 sentences, searchable, first words name the subject",
"tags": ["12 lowercase tags, Hinglish and English"], "hashtags": ["#shorts", "3-4 more"],
"music_mood": "one of: curious, epic, mysterious",
"instagram_caption": "hook line, one line of value, a question",
"pinned_comment": "one specific question about this subject",
"confidence_notes": "which claims you are least sure of"}}"""

DEEP_CHECK = """You are a mechanical and civil engineer checking a script before it is published.
CHECKED FACTS (the only allowed source): {facts}

1. Compare every line with the checked facts. Correct whatever contradicts them, and remove any claim or number
   that is not in them. Speed, force and weight are different things: fix any mix-up.
2. Check the logic: does the first answer really work, is the second danger real, does the ending solve it?
3. Keep the language, the scene count, the order and every "beat" tag. Change only what is wrong.
Return the full corrected JSON only.

SCRIPT:
{script}"""


def _words(s: str) -> int:
    return len((s or "").split())


def structure_problems(script: dict, d: dict) -> list[str]:
    """What is wrong with a deep script's structure; empty list = good. Pure code, no AI."""
    sc = script.get("scenes") or []
    if not sc:
        return ["no scenes"]
    total = sum(_words(s["narration"]) for s in sc) or 1
    start, pos = {}, 0
    order = []
    for s in sc:
        b = s.get("beat")
        if b not in BEATS:
            return [f"scene without a valid beat: {b!r}"]
        if b not in start:
            start[b] = pos
        order.append(BEATS.index(b))
        pos += _words(s["narration"])
    p = []
    missing = [b for b in BEATS if b not in start]
    if missing:
        return [f"missing beats: {', '.join(missing)}"]
    if order != sorted(order):
        p.append("beats out of order")
    lo, hi = d["words"]
    if not lo * 0.93 <= total <= hi * 1.07:
        p.append(f"{total} words, needs {lo}-{hi}")
    if len(sc) < d["min_scenes"]:
        p.append(f"{len(sc)} scenes, needs at least {d['min_scenes']}")
    opening = " ".join(s["narration"] for s in sc if s["beat"] in ("hook", "question"))
    if not re.search(r"\d", opening):
        p.append("no number in the opening")
    if opening.lower().startswith(GREETINGS):
        p.append("opens with a greeting")
    q = [s for s in sc if s["beat"] == "question"]
    if not any("?" in s["narration"] for s in q):
        p.append("the question beat asks nothing")
    if start["wrong_belief"] > d["question_by_words"] * 1.15:
        p.append(f"question lands after {start['wrong_belief']} words, limit {d['question_by_words']}")
    a = 100 * start["answer"] / total
    if a < d["answer_after_pct"] - 5:           # asked for 25%, a near miss is fine
        p.append(f"answer starts at {a:.0f}%, must be after {d['answer_after_pct']}%")
    t = 100 * start["twist"] / total
    lo_t, hi_t = d["twist_between_pct"]
    if not lo_t - 3 <= t <= hi_t + 3:
        p.append(f"twist at {t:.0f}%, must be {lo_t}-{hi_t}%")
    cut = [i + 1 for i, s in enumerate(sc) if not _finished(s["narration"])]
    if cut:
        p.append(f"scene {cut[0]} is cut off mid-sentence")
    return p


def write_deep(cfg, llm, posted: list[dict], done: list[str]) -> dict:
    """A deep Short script that passes the structure check, or RuntimeError (no post beats a weak one)."""
    from . import writer
    d = settings(cfg)["deep_short"]["format"]
    data = load(cfg)
    brief = next_brief(data, posted)
    if not brief:
        raise RuntimeError("no fact-checked question left for a deep Short (add more to data/research)")
    facts = {k: v for k, v in brief.items() if k != "id"}
    lo, hi = d["words"]
    prompt = DEEP.format(
        seconds=int((lo + hi) / 2 / WPS), name=cfg.channel.name, language_rule=writer._lang_rule(cfg),
        proof=_proof(data, "deep_hi"),
        **facts,
        recent="; ".join(done[:80]) or "none", avoid="; ".join(cfg.safety.avoid_topics),
        q_words=d["question_by_words"], a_pct=d["answer_after_pct"],
        t_lo=d["twist_between_pct"][0], t_hi=d["twist_between_pct"][1],
        min_words=lo, max_words=hi, min_scenes=d["min_scenes"], max_scenes=d["max_scenes"])
    def problems(sc: dict) -> list[str]:
        extra = stray_numbers(sc, brief)
        return structure_problems(sc, d) + ([f"numbers not in the checked facts: {', '.join(extra)}"] if extra else [])

    notes, last = "", None
    for attempt in range(4):
        try:
            script = writer._validate(writer._extract_json(llm.complete(writer.SYSTEM, prompt + notes, 8000, 0.8)))
            script["format"] = d["id"]
            if not writer.language_ok(cfg, script):
                raise ValueError(f"not in {cfg.channel.language}")
            bad = problems(script)
            if bad:
                raise ValueError("; ".join(bad))
            checked = writer._validate(writer._extract_json(llm.complete(
                writer.SYSTEM, DEEP_CHECK.format(
                    facts=json.dumps(facts, ensure_ascii=False), script=json.dumps(script, ensure_ascii=False)), 8000, 0.2)))
            checked["format"], checked["brief_id"] = d["id"], brief["id"]
            bad = problems(checked)
            if bad or not writer.language_ok(cfg, checked):
                raise ValueError("after the engineer check: " + ("; ".join(bad) or "language changed"))
            log.info("deep Short: '%s', %d words, %d scenes, attempt %d", checked["title"],
                     writer._words(checked), len(checked["scenes"]), attempt + 1)
            return checked
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("deep Short attempt %d rejected: %s", attempt + 1, e)
            notes = f"\n\nYOUR LAST SCRIPT WAS REJECTED: {str(e)[:400]}. Fix exactly that and write it again."
    raise RuntimeError(f"Deep Short script failed: {last}")
