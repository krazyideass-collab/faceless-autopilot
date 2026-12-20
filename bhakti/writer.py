"""Gujarati script writer for one deity reel, guided by today's winners + the learned playbook."""
from __future__ import annotations

import json
import logging
import random
import re

from . import core

log = logging.getLogger("bhakti.writer")

SYSTEM = """You write viral, ORIGINAL Gujarati devotional Instagram Reels for the page
"મેલડી ને ચામુંડા નો ઘેલો" (Meldi ane Chamunda no ghelo). You are a lifelong devotee: your words
are full of love, pride and respect for Maa, simple enough for every Gujarati family, and they
make people comment "Jay Maa", tag family and share. Write in natural spoken Gujarati
(Gujarati script), with Kathiyawadi warmth where it fits. Never copy anyone's lines."""

PROMPT = """Write today's reel for {name_gu} ({name_en}).

ABOUT MAA (use respectfully; present legends as 'manyata che ke', never as verified history):
{context}

FORMAT: {fmt_id} — {fmt_brief}
DAY: {weekday}, {date}
{playbook}
{winners}
{own}
RULES
- Spelling: Maa (mother) is "મા" — e.g. "મેલડી મા", "જય ચામુંડા મા", "માના આશીર્વાદ". Never write "માં"
  for Maa ("માં" means "in"). Write numbers in Gujarati words. No English words in the lines.
- 4 to 5 lines of narration, each line 3-8 Gujarati words (each line is shown big on screen while
  it is spoken). Total spoken length about {seconds} seconds: SHORT, so people watch it twice.
  First line = the hook: it must stop the scroll in 1-2 seconds (strong emotion, pride, a question,
  or a blessing aimed straight at the viewer and their family). No slow introduction.
- Make it something people forward on WhatsApp: a blessing for the viewer's mother, father,
  children or whole family, or a feeling every devotee shares.
- The last line is the call to action: invite viewers to write "{jay}" in the comments AND send this
  blessing to their family / mother on WhatsApp (a blessing, never a threat or "or else").
- The last line should flow back into the first so the reel loops smoothly.
- Respect and positivity only. NEVER: {never}
- hook_text: max 4 Gujarati words shown at the top for the first 2.5 seconds (not the same as line 1).
- caption: line 1 = searchable keywords in Roman script (e.g. "{name_en} status | Jay {name_en} Gujarati reel"),
  line 2-3 = a warm Gujarati line + the comment prompt. No hashtags in the caption.
- hashtags: exactly {n_tags}, most relevant first, must include {core_tags}.
- pinned_comment: short Gujarati line inviting "{jay}" replies.
- music_mood: one of garba, energetic, aarti, powerful, calm (fits the words).
- image_note: 1 short English phrase adding today's mood/scene to the painting (e.g. "at sunrise with
  marigold rain"), never text in the image.

Return JSON only:
{{"format": "{fmt_id}", "topic": "...", "hook_text": "...", "lines": ["..."], "caption": "...",
  "hashtags": ["#..."], "pinned_comment": "...", "music_mood": "...", "image_note": "...",
  "inspired_by": "which winner or playbook idea you learned from (or 'playbook')"}}"""

GU = re.compile(r"[\u0A80-\u0AFF]")


def _playbook(cfg, deity) -> str:
    pb = core.read_json(core.data(cfg, f"playbook-{deity}.json"), {})
    lines = []
    for k, label in (("formats_that_win", "Formats that win"), ("hooks", "Hooks"), ("line_style", "Line style"),
                     ("visual_rules", "On-screen"), ("engagement", "Engagement"), ("avoid", "Avoid")):
        items = [str(x) for x in (pb.get(k) or [])][:6]
        if items:
            lines.append(f"- {label}: " + " • ".join(items))
    return ("PLAYBOOK learned by watching today's top reels for this Maa (apply it, stay original):\n"
            + "\n".join(lines) + "\n") if lines else ""


def _winners(winners) -> str:
    if not winners:
        return ""
    rows = [f"- {w['likes']} likes / {w['comments']} comments / {w['views']} views | {w['creator']} | "
            f"{w['title'][:110]}" for w in winners[:6]]
    return ("TOP REELS RIGHT NOW (learn why they work; never reuse their words):\n" + "\n".join(rows) + "\n")


def _own(cfg, deity) -> str:
    posts = [p for p in core.read_json(core.data(cfg, "posts.json"), []) if p.get("deity") == deity and p.get("stats")]
    if len(posts) < 3:
        return ""
    def eng(p):
        s = p["stats"]
        return s.get("likes", 0) + 3 * s.get("shares", 0) + 2 * s.get("saved", 0) + 2 * s.get("comments", 0)
    posts.sort(key=eng, reverse=True)
    best, worst = posts[:2], posts[-2:]
    f = lambda ps: "; ".join(f"{p['format']}: \"{p.get('hook', '')[:50]}\" ({p['stats'].get('views', 0)} views)" for p in ps)
    return f"OUR PAGE'S RESULTS — best: {f(best)} | weakest: {f(worst)}. Do more of what worked.\n"


def choose_format(cfg, deity: str, day_index: int) -> dict:
    fmts = list(cfg.formats)
    posts = [p for p in core.read_json(core.data(cfg, "posts.json"), []) if p.get("deity") == deity]
    recent = [p.get("format") for p in posts[-3:]]
    scored = {}
    for p in posts:
        if p.get("stats"):
            s = p["stats"]
            scored.setdefault(p["format"], []).append(s.get("likes", 0) + 3 * s.get("shares", 0) + 2 * s.get("saved", 0))
    if scored and random.random() < 0.4:            # exploit what works for our page
        best = max(scored, key=lambda k: sum(scored[k]) / len(scored[k]))
        if best not in recent[-1:]:
            return next(f for f in fmts if f["id"] == best)
    offset = 0 if deity == "meldi" else 3           # the two reels of a day never share a format
    for k in range(len(fmts)):
        f = fmts[(day_index + offset + k) % len(fmts)]
        if f["id"] not in recent[-2:]:
            return f
    return fmts[(day_index + offset) % len(fmts)]


def _clean_tags(tags, core_tags, n):
    out = []
    for t in list(core_tags) + list(tags or []):
        t = "#" + re.sub(r"[^\w\u0A80-\u0AFF]", "", str(t).lstrip("#")).lower()
        if len(t) > 2 and t not in out:
            out.append(t)
    return out[:n]


def write(cfg, deity: str, winners: list[dict], day_index: int) -> dict:
    d = cfg.deities[deity]
    fmt = choose_format(cfg, deity, day_index)
    today = core.now(cfg)
    prompt = PROMPT.format(
        name_gu=d["name_gu"], name_en=d["name_en"], context=d["context"].strip(), fmt_id=fmt["id"],
        fmt_brief=fmt["brief"], weekday=today.strftime("%A"), date=today.strftime("%d %B %Y"),
        playbook=_playbook(cfg, deity), winners=_winners(winners), own=_own(cfg, deity), seconds=18,
        jay=d["jay"], never="; ".join(cfg.safety.never), n_tags=cfg.instagram.max_hashtags,
        core_tags=", ".join(d["hashtags_core"]))
    llm = core.llm(cfg)
    last = None
    for attempt in range(3):
        try:
            from autopilot.writer import _extract_json
            s = _extract_json(llm.complete(SYSTEM, prompt, cfg.llm.max_tokens, cfg.llm.temperature))
            lines = [str(x).strip() for x in s.get("lines", []) if str(x).strip()]
            if not (3 <= len(lines) <= 7) or sum(bool(GU.search(x)) for x in lines) < len(lines) - 1:
                raise ValueError(f"bad lines: {lines[:2]}")
            bad = re.search(r"શેર નહીં કર|share nahi|નહીંતર|ખરાબ થશે|શ્રાપ|lottery|લોટરી", " ".join(lines), re.I)
            if bad:
                raise ValueError(f"unsafe phrase: {bad.group(0)}")
            s["lines"] = lines[:6]
            s["format"] = fmt["id"]
            s["deity"] = deity
            s["hashtags"] = _clean_tags(s.get("hashtags"), d["hashtags_core"], cfg.instagram.max_hashtags)
            s.setdefault("hook_text", d["jay"])
            s.setdefault("music_mood", "garba")
            return s
        except Exception as e:  # noqa: BLE001
            last = e
            log.warning("writer: attempt %d failed: %s", attempt + 1, e)
    raise RuntimeError(f"writer failed for {deity}: {last}")


def caption(cfg, script: dict) -> str:
    d = cfg.deities[script["deity"]]
    body = script.get("caption", "").strip() or d["jay"]
    return (f"{body}\n\n🙏 {d['jay']} 🙏\n📲 આ આશીર્વાદ તમારા પરિવારને WhatsApp પર મોકલો\n"
            f"🔔 Follow @{core.handle(cfg)} — રોજ મા ના દર્શન\n\n"
            + " ".join(script["hashtags"]))


def demo(deity: str) -> dict:
    """Offline sample script (for local test renders without an API key)."""
    if deity == "meldi":
        return {"deity": "meldi", "format": "bhakt_bhavna", "topic": "Maa is always with you",
                "hook_text": "માં છે ને!", "music_mood": "garba",
                "lines": ["જ્યારે આખી દુનિયા સાથ છોડી દે,", "ત્યારે એક જ નામ યાદ આવે છે,",
                          "મારી મેલડી માં.", "ના રાજ જોઈએ, ના રજવાડું,", "માં તારા ચરણ એ જ મારું ઘર.",
                          "કોમેન્ટમાં લખો જય મેલડી માં, અને પરિવારને મોકલો."],
                "caption": "Meldi Maa status | Jay Meldi Maa Gujarati reel\nમાં નો સાથ હોય તો કોઈ ડર નથી.",
                "hashtags": ["#meldimaa", "#jaymeldimaa", "#gujarati", "#malataj", "#mataji"],
                "pinned_comment": "જય મેલડી માં 🙏 લખીને આશીર્વાદ લો"}
    return {"deity": "chamunda", "format": "shubh_savar", "topic": "Morning darshan",
            "hook_text": "સુપ્રભાત ભક્તો", "music_mood": "aarti",
            "lines": ["આજના દિવસની શરૂઆત કરીએ,", "ચોટીલા વાળી માં ના નામથી.", "માં ચામુંડા સદા સહાયતે,",
                      "તમારા ઘરમાં સુખ શાંતિ રહે,", "દરેક કામમાં માં નો સાથ મળે.",
                      "કોમેન્ટમાં લખો જય ચામુંડા માં."],
            "caption": "Chamunda Maa status | Chotila Chamunda Maa darshan\nમાં ના આશીર્વાદ સાથે દિવસ શરૂ કરો.",
            "hashtags": ["#chamundamaa", "#chotila", "#gujarati", "#jaychamundamaa", "#mataji"],
            "pinned_comment": "જય ચામુંડા માં 🙏"}
