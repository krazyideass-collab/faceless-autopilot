"""Content intelligence: WATCH the top-performing videos (not just read their titles) and learn
script, language, storytelling, engagement devices, graphics/design and topic choice.

- YouTube winners: Gemini watches the public Short directly from its URL.
- Instagram winners: the Business Discovery API gives the Reel's video file for watched
  public creator accounts; it's sent to Gemini inline (nothing is stored or re-posted).
- Owner references: screen recordings dropped in assets/references/ are analysed once.

Every analysis is merged into data/research/playbook-<engine>.json — a rolling, de-duplicated
playbook the writer reads on EVERY post (not only research days).
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
from datetime import datetime
from pathlib import Path

import requests

log = logging.getLogger(__name__)
GEM = "https://generativelanguage.googleapis.com/v1beta"

ANALYSE = """You are a top short-form video strategist. Watch this {platform} video (it got
{views} views, {likes} likes, {comments} comments) and explain precisely WHY it performs.
Return JSON only:
{{
  "topic": "what it is about",
  "why_this_topic": "why this topic wins attention (curiosity gap, scale, relatability, desi relevance, surprise...)",
  "hook": "the exact first 1-2 lines / first frame and why it stops the scroll",
  "script_structure": "beat-by-beat structure with rough timestamps",
  "language": "language/register, Hinglish mix, words per second, sentence length, voice tone and pauses",
  "storytelling": "how tension is built and paid off; loop or twist",
  "engagement_devices": ["comment prompts, share triggers, on-screen nudges..."],
  "visual_style": {{"cuts_per_10s": 0, "footage": "stock / 3D / animation / photos / screen text...",
                    "captions": "font, size, colour, position, highlight style",
                    "graphics": "arrows, zooms, maps, counters, stickers, colour grade...",
                    "first_frame": "what the cover/first frame shows"}},
  "duration_seconds": 0,
  "copy_this": ["3-5 concrete, reusable techniques"],
  "avoid": ["anything weak or risky"]
}}"""

PLAYBOOK_MERGE = """Merge these video analyses into ONE compact, practical playbook for a faceless
{lang} facts channel. Keep only techniques that repeat across winners or are clearly powerful.
Never include religious, political or sensitive topics. Return JSON only:
{{"topics_that_win": ["..."], "hooks": ["..."], "script_rules": ["..."], "language_rules": ["..."],
  "storytelling": ["..."], "engagement": ["..."], "visual_rules": ["..."], "avoid": ["..."]}}
Max 6 short items per list.

PREVIOUS PLAYBOOK:
{previous}

NEW ANALYSES:
{analyses}"""


def _gemini(key: str, models: list[str], parts: list[dict], max_tokens: int = 4096) -> dict | None:
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": max_tokens,
                                 "responseMimeType": "application/json"}}
    for m in models:
        if m.startswith("gemma"):
            continue                          # Gemma can't watch video
        try:
            r = requests.post(f"{GEM}/models/{m}:generateContent", params={"key": key},
                              json=body, timeout=240)
        except requests.exceptions.RequestException:
            continue
        if r.status_code in (404, 429, 500, 503):
            continue
        if r.status_code >= 400:
            log.warning("intel: Gemini %s %s: %s", m, r.status_code, r.text[:160])
            continue
        text = "".join(p.get("text", "") for p in
                       (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", []))
        try:
            s, e = text.find("{"), text.rfind("}")
            return json.loads(text[s:e + 1])
        except Exception:  # noqa: BLE001
            continue
    return None


def _video_part(w: dict, ig_token: str | None, ig_uid: str | None, version: str) -> dict | None:
    if w["platform"] == "youtube":
        vid = w["url"].rstrip("/").split("/")[-1]
        return {"fileData": {"fileUri": f"https://www.youtube.com/watch?v={vid}", "mimeType": "video/*"}}
    if w.get("video_url"):
        try:
            data = requests.get(w["video_url"], timeout=90).content
            if 0 < len(data) <= 18_000_000:
                return {"inlineData": {"mimeType": "video/mp4", "data": base64.b64encode(data).decode()}}
        except requests.exceptions.RequestException:
            pass
    return None


def analyse(cfg, key: str, winners: list[dict], ig_token: str | None = None,
            ig_uid: str | None = None, top: int = 3) -> list[dict]:
    models = [cfg.llm.get("gemini_model", "gemini-flash-latest")] + list(cfg.llm.get("gemini_fallback_models") or [])
    out = []
    seen = set()
    log_file = Path(cfg.paths.data_dir) / "research" / f"analyses-{cfg.platform}.jsonl"
    if log_file.exists():
        for line in log_file.read_text(encoding="utf-8").splitlines():
            try:
                seen.add(json.loads(line)["source"]["url"])
            except Exception:  # noqa: BLE001
                pass
    fresh = [w for w in winners if w["url"] not in seen]          # never watch the same video twice
    # owner-picked references first, then by score
    for w in sorted(fresh, key=lambda x: (not x.get("reference"), -x["score"]))[:top]:
        part = _video_part(w, ig_token, ig_uid, cfg.publish.graph_api_version)
        prompt = ANALYSE.format(platform=w["platform"], views=w["views"], likes=w["likes"], comments=w["comments"])
        parts = ([part] if part else []) + [{"text": prompt + ("" if part else
                 f"\n\n(Video not available — analyse from the caption only:)\n{w.get('text', '')[:1200]}")}]
        a = _gemini(key, models, parts)
        if a:
            a["source"] = {k: w[k] for k in ("platform", "creator", "url", "views", "likes", "comments")}
            a["watched"] = bool(part)
            out.append(a)
            log.info("intel: analysed %s (%s) — %s", w["url"], "watched" if part else "caption only",
                     str(a.get("why_this_topic", ""))[:90])
    return out


def analyse_owner_recordings(cfg, key: str, folder: Path, seen_file: Path) -> list[dict]:
    """Screen recordings the owner drops in assets/references/ (each analysed once)."""
    seen = set(json.loads(seen_file.read_text())) if seen_file.exists() else set()
    models = [cfg.llm.get("gemini_model", "gemini-flash-latest")] + list(cfg.llm.get("gemini_fallback_models") or [])
    out = []
    for f in sorted(folder.glob("*.mp4")) + sorted(folder.glob("*.mov")):
        h = hashlib.sha1(f.read_bytes()).hexdigest()[:12]
        if h in seen or f.stat().st_size > 18_000_000:
            continue
        part = {"inlineData": {"mimeType": "video/mp4" if f.suffix == ".mp4" else "video/quicktime",
                               "data": base64.b64encode(f.read_bytes()).decode()}}
        a = _gemini(key, models, [part, {"text": ANALYSE.format(platform="Instagram (owner reference)",
                                                                  views="many", likes="many", comments="many")}])
        if a:
            a["source"] = {"platform": "owner_reference", "file": f.name}
            a["watched"] = True
            out.append(a)
            seen.add(h)
    seen_file.parent.mkdir(parents=True, exist_ok=True)
    seen_file.write_text(json.dumps(sorted(seen)))
    return out


def update_playbook(cfg, key: str, analyses: list[dict]) -> dict:
    d = Path(cfg.paths.data_dir) / "research"
    d.mkdir(parents=True, exist_ok=True)
    pb_file = d / f"playbook-{cfg.platform}.json"
    log_file = d / f"analyses-{cfg.platform}.jsonl"
    previous = json.loads(pb_file.read_text()) if pb_file.exists() else {}
    if not analyses:
        return previous
    with log_file.open("a", encoding="utf-8") as fh:
        for a in analyses:
            fh.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), **a}, ensure_ascii=False) + "\n")
    models = [cfg.llm.get("gemini_model", "gemini-flash-latest")] + list(cfg.llm.get("gemini_fallback_models") or [])
    lang = {"hinglish": "Hinglish (Hindi in Roman script)"}.get(cfg.channel.language, "English")
    merged = _gemini(key, models, [{"text": PLAYBOOK_MERGE.format(
        lang=lang, previous=json.dumps({k: v for k, v in previous.items() if k != "updated"}, ensure_ascii=False),
        analyses=json.dumps(analyses, ensure_ascii=False)[:30000])}])
    if merged:
        merged["updated"] = datetime.now().isoformat(timespec="seconds")
        merged["based_on"] = previous.get("based_on", 0) + len(analyses)
        pb_file.write_text(json.dumps(merged, indent=2, ensure_ascii=False))
        log.info("intel: playbook updated (%d analyses so far)", merged["based_on"])
        return merged
    return previous


def playbook_prompt(cfg) -> str:
    pb_file = Path(cfg.paths.data_dir) / "research" / f"playbook-{cfg.platform}.json"
    if not pb_file.exists():
        return ""
    pb = json.loads(pb_file.read_text())
    lines = []
    for k, label in (("topics_that_win", "Topics that win"), ("hooks", "Hooks"), ("script_rules", "Script"),
                     ("language_rules", "Language"), ("storytelling", "Storytelling"),
                     ("engagement", "Engagement"), ("engagement_devices", "Engagement"), ("visual_rules", "On-screen/visual"), ("avoid", "Avoid")):
        items = [str(x) for x in (pb.get(k) or [])][:6]
        if items:
            lines.append(f"{label}: " + " • ".join(items))
    if not lines:
        return ""
    return ("\nPLAYBOOK learned by WATCHING the top-performing videos in our niche (apply it, "
            "while staying original and within every rule above):\n" + "\n".join(lines) + "\n")
