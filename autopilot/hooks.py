"""Hook check: score each script's spoken hook before the video is made, and rewrite a WEAK one.

The scorer is the vendored hookscore.py (MIT, see vendor/LICENSE-hookscore) with the Hinglish
word lists in vendor/hinglish.json. It is five local text checks: no network, no keys, no cost.
It scores English and Roman-script Hinglish only. Devanagari and Gujarati hooks are skipped,
because the scorer cannot read them and a score would be meaningless.

A WEAK hook is rewritten by the same LLM that wrote the script (cfg.llm: Gemini free tier unless
an Anthropic key is set), which proposes a few alternatives for the first sentence only. Each is
scored locally and the best one is kept only if it scores higher than the original. Production
never stops here: if no alternative is better, the original hook stays.
"""
from __future__ import annotations

import json
import logging
import re

from .vendor import hookscore

log = logging.getLogger(__name__)

SCORED_LANGUAGES = ("en", "hinglish")
UNREADABLE = re.compile(r"[\u0900-\u097F\u0A80-\u0AFF]")      # Devanagari, Gujarati
SENTENCE = re.compile(r"^(.+?[.!?]+)(\s+|$)", re.S)


def split_hook(script: dict) -> tuple[str, str]:
    """(hook, rest of scene 1). The hook is scene 1's first sentence (plus the next one when the
    first has under 5 words), or all of scene 1 when the sentence runs on into scene 2."""
    first = (script.get("scenes") or [{}])[0].get("narration", "").strip()
    hook, rest = "", first
    while rest:
        m = SENTENCE.match(rest)
        if not m:                        # no sentence end in scene 1: all of it is the hook
            return (hook + " " + rest).strip(), ""
        hook, rest = (hook + " " + m.group(1)).strip(), rest[m.end():].strip()
        if len(hook.split()) >= 5:       # "That glowing water?" is a set-up, not the whole hook
            break
    return hook, rest


def score(text: str, language: str = "en") -> dict | None:
    """Score one hook. None means it was not scored (language the scorer can't read)."""
    text = (text or "").strip().rstrip(",;:—-").strip()
    if not text or language not in SCORED_LANGUAGES or UNREADABLE.search(text):
        return None
    results, overall, verdict, flags = hookscore.run(text)
    return {"hook": text, "score": round(overall, 1), "verdict": verdict, "flags": flags,
            "weakest": min(hookscore.CHECKS, key=lambda c: results[c][0]),
            "checks": {k: {"score": round(v[0], 1), "detail": v[1]} for k, v in results.items()}}


REWRITE = """The first sentence of this short-video script is the spoken hook. A hook checker scored it
{score}/100 ({verdict}). What it found:
{findings}

TOPIC: {topic}
CURRENT HOOK: {hook}
WHAT IS SAID NEXT: {after}
REST OF THE SCRIPT: {story}

Write {n} different replacements for the hook sentence only. Rules:
- Use only facts that are already in this script. Nothing new, nothing exaggerated. It must stay TRUE.
- 5-9 words, sayable in under 2.5 seconds, one complete sentence that reads naturally before
  "WHAT IS SAID NEXT".
- Open on the most surprising concrete thing (a number, a name, an extreme or a flat
  contradiction) in the first 3 words. Speak to the viewer ("you"{you_hi}) or open with a command.
- Put something at stake: what is wrong, hidden, lost, never or only.
- No greeting, no "did you know", no "in this video", no question, no hashtag, no emoji.
- Language: {language_rule}
- Never touch religion, politics, health claims or other sensitive topics.
Return only JSON: {{"hooks": ["...", "..."]}}"""


def _findings(s: dict) -> str:
    lines = [f"- {k}: {v['score']:.0f}/100, {v['detail']}" for k, v in s["checks"].items() if v["score"] < 70]
    lines += [f"- dealbreaker: {f}" for f in s["flags"]]
    return "\n".join(lines) or "- nothing specific"


def _candidates(cfg, llm, script: dict, hook: str, s: dict, n: int = 5) -> list[str]:
    from .writer import _extract_json, _lang_rule
    rest = split_hook(script)[1]
    after = rest or (script["scenes"][1]["narration"] if len(script["scenes"]) > 1 else "")
    story = " ".join(x["narration"] for x in script["scenes"])[:1500]
    hinglish = cfg.channel.get("language") == "hinglish"
    prompt = REWRITE.format(score=s["score"], verdict=s["verdict"], findings=_findings(s),
                            topic=script.get("topic", ""), hook=hook, after=after[:300], story=story,
                            n=n, you_hi=" / 'tum' / 'aap'" if hinglish else "",
                            language_rule=_lang_rule(cfg))
    from .writer import SYSTEM
    raw = llm.complete(SYSTEM, prompt, 600, 0.8)
    data = _extract_json(raw)
    out = data.get("hooks") if isinstance(data, dict) else None
    return [h.strip() for h in (out or []) if isinstance(h, str) and h.strip()][:n * 2]


def set_hook(script: dict, new: str) -> None:
    """Put a new hook in place of scene 1's first sentence (the rest of the script is unchanged)."""
    hook, rest = split_hook(script)
    first = script["scenes"][0]
    if rest:
        first["narration"] = f"{new} {rest}"
        return
    first["narration"] = new
    # the old hook ran on into scene 2 ("Barn owls hunt in dead silence," + "but ..."): the new one is
    # a whole sentence, so scene 2 starts a new sentence
    if len(script["scenes"]) > 1 and re.search(r"[.!?]$", new):
        nxt = script["scenes"][1]["narration"]
        script["scenes"][1]["narration"] = nxt[:1].upper() + nxt[1:]


def improve(cfg, llm, script: dict, rounds: int = 2) -> dict:
    """Score the hook; if WEAK, rewrite it (up to `rounds` tries) and keep the best scorer.
    The result is recorded in script["hook_check"]. Never raises: a failure keeps the script."""
    if not cfg.get("hook_check", {}).get("enabled", True):
        return script
    language = str(cfg.channel.get("language", "en")).lower()
    hook = split_hook(script)[0]
    before = score(hook, language)
    if before is None:
        script["hook_check"] = {"hook": hook, "skipped": f"not scored ({language} or non-Roman script)"}
        log.info("hook check skipped (%s): %s", language, hook[:80])
        return script
    record = {"hook": before["hook"], "score": before["score"], "verdict": before["verdict"]}
    log.info("hook check: %.1f %s  %s", before["score"], before["verdict"], before["hook"])
    if before["verdict"] != "WEAK":
        script["hook_check"] = record
        return script
    from .writer import HINGLISH_MARKERS, sensitive_hit
    best, tried = before, []
    for _ in range(rounds):
        try:
            cands = _candidates(cfg, llm, script, best["hook"], best)
        except Exception as e:  # noqa: BLE001  (LLM down or bad JSON: keep what we have)
            log.warning("hook rewrite failed: %s", e)
            break
        for c in cands:
            if len(c.split()) > 12 or sensitive_hit(c, "narration"):
                continue
            if language == "hinglish" and not HINGLISH_MARKERS & set(re.findall(r"[a-z']+", c.lower())):
                continue                        # came back in plain English
            s = score(c, language)
            if s:
                tried.append({"hook": c, "score": s["score"], "verdict": s["verdict"]})
                if s["score"] > best["score"]:
                    best = s
        if best["verdict"] != "WEAK":
            break
    if best is not before:
        set_hook(script, best["hook"])
        record.update(new_hook=best["hook"], new_score=best["score"], new_verdict=best["verdict"])
        log.info("hook rewritten: %.1f %s -> %.1f %s  %s", before["score"], before["verdict"],
                 best["score"], best["verdict"], best["hook"])
    else:
        log.info("hook rewrite: no alternative scored higher, keeping the original")
    record["tried"] = tried
    script["hook_check"] = record
    return script


def report(scripts: list[tuple[str, dict]]) -> str:
    """Plain-text table for a list of (label, script) pairs, used by tools/hook_check.py."""
    rows = []
    for label, sc in scripts:
        hc = sc.get("hook_check") or {}
        if "skipped" in hc:
            rows.append(f"{label} | {hc['hook']} | not scored |  | ")
            continue
        new = f"{hc['new_hook']} | {hc['new_score']} {hc['new_verdict']}" if hc.get("new_hook") else " | "
        rows.append(f"{label} | {hc.get('hook')} | {hc.get('score')} {hc.get('verdict')} | {new}")
    return "\n".join(rows)


if __name__ == "__main__":     # quick manual check: python -m autopilot.hooks "your hook"
    import sys
    print(json.dumps(score(" ".join(sys.argv[1:]), "hinglish"), indent=2, ensure_ascii=False))
