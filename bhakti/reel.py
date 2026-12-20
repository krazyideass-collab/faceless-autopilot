"""Turn a Gujarati script into a finished 1080x1920 devotional Reel.

art video (cairo) + optional AI-painted hero + Gujarati voice + own devotional music (ducked)
+ big Gujarati on-screen lines (libass shapes Gujarati correctly) + top-right page watermark.
"""
from __future__ import annotations

import base64
import csv
import logging
import random
from pathlib import Path

import requests

from autopilot.config import ROOT
from autopilot.media import duration, ffmpeg

from . import art, core

log = logging.getLogger("bhakti.reel")
FONTS = ROOT / "assets" / "fonts" / "bhakti"
MUSIC = ROOT / "assets" / "music" / "bhakti"


# ───────────── AI hero painting ─────────────
def paint_hero(cfg, script: dict, out: Path) -> Path | None:
    key = core.env("GEMINI_API_KEY")
    if not key or not cfg.art.ai_hero:
        return None
    d = cfg.deities[script["deity"]]
    prompt = d["image_prompt"].strip() + (f", {script['image_note']}" if script.get("image_note") else "")
    for model in cfg.art.image_models:
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key}, timeout=180,
                json={"contents": [{"parts": [{"text": prompt}]}],
                      "generationConfig": {"responseModalities": ["TEXT", "IMAGE"],
                                           "imageConfig": {"aspectRatio": "4:5"}}})
            if r.status_code >= 400:
                log.info("hero: %s %s %s", model, r.status_code, r.text[:140])
                continue
            for p in r.json()["candidates"][0]["content"]["parts"]:
                if "inlineData" in p:
                    out.write_bytes(base64.b64decode(p["inlineData"]["data"]))
                    log.info("hero: painted with %s", model)
                    return out
        except Exception as e:  # noqa: BLE001
            log.info("hero: %s failed: %s", model, e)
    log.info("hero: no image model available — using drawn emblem art")
    return None


# ───────────── voice ─────────────
SARVAM = "https://api.sarvam.ai/text-to-speech"


def _sarvam_line(text: str, v, key: str, out: Path) -> None:
    body = {"text": text, "model": v.get("sarvam_model", "bulbul:v3"), "speaker": v["speaker"],
            "pace": v.get("pace", 0.92), "temperature": v.get("temperature", 0.6),
            "speech_sample_rate": 48000, "enable_preprocessing": True}
    last = ""
    for lang_field in ("target_language_code", "language_code"):
        r = requests.post(SARVAM, timeout=120, headers={"api-subscription-key": key},
                          json={**body, lang_field: "gu-IN"})
        if r.status_code < 400:
            out.write_bytes(base64.b64decode("".join(r.json()["audios"])))
            return
        last = f"{r.status_code} {r.text[:200]}"
        if r.status_code not in (400, 422):
            break
    raise RuntimeError(f"Sarvam TTS {last}")


import re as _re

_MAA = _re.compile(r"(મેલડી|ચામુંડા|મોગલ|જય|મારી|તારી|મારા|આપણી|હે|ઓ)\s+માં(?=[\s,.!?]|$)")


def speakable(text: str) -> str:
    """Spoken Gujarati fixes: Maa (mother) is "મા"; "માં" is pronounced "maan" (= "in")."""
    t = _MAA.sub(lambda m: m.group(1) + " મા", text)
    t = _re.sub(r"^માં(?=[\s,!])", "મા", t)
    t = t.replace("માં ના ", "માના ").replace("માં ની ", "માની ").replace("માં નો ", "માનો ")
    t = _re.sub(r"[🙏🚩🔱🌺✨❤️🔔]", "", t)
    return t.strip()


def _sarvam(cfg, script: dict, work: Path):
    """Natural Indian Gujarati voice (Sarvam Bulbul), one call per line for exact timing."""
    from autopilot.voice import VOICE_MASTER
    key = (core.env("SARVAM_API_KEY") or "").strip()
    if not key.isascii() or "•" in key or "*" in key or len(key) < 20:
        raise RuntimeError("SARVAM_API_KEY looks wrong (masked or not the full key) — copy the full key "
                           "from dashboard.sarvam.ai → API keys and update the GitHub secret")
    sv = dict(cfg.voice.sarvam)
    sv["speaker"] = (sv.get("speakers") or {}).get(script["deity"], sv.get("speaker", "shreya"))
    gap = float(sv.get("gap", 0.38))
    parts, durs = [], []
    for i, ln in enumerate(script["lines"]):
        raw = work / f"sv_{i:02d}.wav"
        _sarvam_line(speakable(ln), sv, key, raw)
        wav = work / f"svp_{i:02d}.wav"
        # trim the model's leading/trailing silence, then add a natural breath between lines
        ffmpeg("-i", str(raw), "-af", "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
               "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
               f"apad=pad_dur={gap}", "-ar", "48000", "-ac", "1", str(wav))
        parts.append(wav)
        durs.append(duration(str(wav)))
    lst = work / "sv_list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    track = work / "voice.wav"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-af", VOICE_MASTER, "-ar", "48000", str(track))
    return track, durs


def voice(cfg, script: dict, work: Path):
    """Order: Sarvam (human-like Gujarati) → Gemini TTS → Edge. BK_VOICE_PROVIDER forces one."""
    from autopilot.voice import resolve_provider, synthesize
    forced = core.env("BK_VOICE_PROVIDER")
    if (forced == "sarvam" or (forced is None and cfg.voice.sarvam.get("enabled", False))) and core.env("SARVAM_API_KEY"):
        try:
            track, durs = _sarvam(cfg, script, work)
            return track, durs, "sarvam:" + ((cfg.voice.sarvam.get("speakers") or {}).get(script["deity"], ""))
        except Exception as e:  # noqa: BLE001
            log.warning("Sarvam voice failed (%s) — falling back", e)
            core.tell_owner(f"⚠️ Sarvam voice failed for {script['deity']} ({str(e)[:150]}); used the backup voice.")
    scenes = [{"narration": speakable(ln)} for ln in script["lines"]]
    gem = core.env("GEMINI_API_KEY")
    provider = forced if forced and forced != "sarvam" else resolve_provider(cfg, None, gem)
    vname = cfg.voice.gemini_voices[0] if provider == "gemini" else cfg.voice.voices[0]
    track, durs, _ = synthesize(scenes, cfg, provider, vname, work, None, gem)
    return track, durs, provider


def _music(mood: str, recent: list[str]) -> Path:
    rows = list(csv.DictReader(open(MUSIC / "credits.csv", encoding="utf-8")))
    pool = [r for r in rows if r["mood"] == mood] or rows
    fresh = [r for r in pool if r["file"] not in recent] or pool
    return MUSIC / random.choice(fresh)["file"]


# ───────────── on-screen text (ASS) ─────────────
def _t(s: float) -> str:
    h, s = divmod(max(s, 0), 3600)
    m, s = divmod(s, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(cfg, script: dict, starts: list[float], durs: list[float], total: float) -> str:
    d = cfg.deities[script["deity"]]
    gold, red = "&H0040C8FF", "&H002020E8"
    hdr = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {art.W}
PlayResY: {art.H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Hook,Baloo Bhai 2 ExtraBold,104,{gold},&H00FFFFFF,&H00101020,&H96000000,0,0,0,0,100,100,0,0,1,7,4,8,90,90,150,1
Style: Line,Baloo Bhai 2 ExtraBold,96,&H00FFFFFF,&H00FFFFFF,&H00151530,&HA0000000,0,0,0,0,100,100,0,0,1,6,5,2,100,100,350,1
Style: End,Baloo Bhai 2 ExtraBold,92,{gold},&H00FFFFFF,&H00101020,&H96000000,0,0,0,0,100,100,0,0,1,6,4,5,90,90,0,1
Style: Small,Baloo Bhai 2 SemiBold,46,&H00FFFFFF,&H00FFFFFF,&H00101020,&H80000000,0,0,0,0,100,100,0,0,1,3,2,5,60,60,0,1
Style: Mark,Baloo Bhai 2 SemiBold,38,{gold},&H00FFFFFF,&H00101020,&H80000000,0,0,0,0,100,100,0,0,1,2.5,1,9,0,80,80,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    ev.append(f"Dialogue: 2,{_t(0)},{_t(total)},Mark,,0,0,0,,{_esc(cfg.channel.display_gu)}")
    ev.append(f"Dialogue: 1,{_t(0.1)},{_t(2.9)},Hook,,0,0,0,,"
              r"{\fad(200,250)\t(0,250,\fscx112\fscy112)\t(250,450,\fscx100\fscy100)}" + _esc(script["hook_text"]))
    for i, (ln, s, du) in enumerate(zip(script["lines"], starts, durs)):
        e = s + du
        last = i == len(script["lines"]) - 1
        col = r"\c" + gold if last else ""
        ev.append(f"Dialogue: 1,{_t(s)},{_t(e)},Line,,0,0,0,,"
                  r"{\fad(120,120)\fscx86\fscy86\t(0,180,\fscx100\fscy100)" + col + "}" + _esc(ln))
    es = total - cfg.render.end_card_seconds
    ev.append(f"Dialogue: 0,{_t(es)},{_t(total)},Small,,0,0,0,,"
              r"{\an7\pos(0,0)\fad(200,0)\bord0\shad0\1c&H100818&\1a&H40&\p1}"
              "m 110 690 l 970 690 970 1140 110 1140{\\p0}")
    ev.append(f"Dialogue: 1,{_t(es)},{_t(total)},End,,0,0,0,,"
              r"{\fad(200,0)\pos(540,820)\t(0,300,\fscx110\fscy110)}" + _esc(d["jay"]))
    ev.append(f"Dialogue: 1,{_t(es + 0.2)},{_t(total)},Small,,0,0,0,,"
              r"{\fad(200,0)\pos(540,960)}" + "કોમેન્ટમાં લખો અને પરિવારને WhatsApp કરો")
    ev.append(f"Dialogue: 1,{_t(es + 0.4)},{_t(total)},Small,,0,0,0,,"
              r"{\fad(200,0)\pos(540,1050)}" + "Follow @" + core.handle(cfg))
    return hdr + "\n".join(ev) + "\n"


def make(cfg, script: dict, out_dir: Path, seed: int = 1, recent_music: list[str] | None = None,
         hero: bool = True) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    deity = script["deity"]
    work = out_dir / f"work_{deity}"
    work.mkdir(exist_ok=True)
    track, durs, provider = voice(cfg, script, work)
    lead = cfg.render.lead_in
    starts, t = [], lead
    for du in durs:
        starts.append(t)
        t += du
    total = min(t + cfg.render.end_card_seconds, cfg.render.max_seconds)
    from . import images
    n_img = max(4, min(7, round(total / 6)))           # a new picture about every 6 seconds
    hero_img = images.for_reel(cfg, script, work, n_img, seed) if hero else []
    bg = art.render(deity, total, work / "art.mp4", hero_img, seed, cfg.render.fps)
    ass = work / "text.ass"
    ass.write_text(build_ass(cfg, script, starts, durs, total), encoding="utf-8")
    music = _music(script.get("music_mood", "garba"), recent_music or [])
    final = out_dir / f"{deity}.mp4"
    mv = cfg.render.music_volume
    ffmpeg("-i", str(bg), "-i", str(track), "-stream_loop", "-1", "-i", str(music),
           "-filter_complex",
           f"[0:v]ass={ass}:fontsdir={FONTS}[v];"
           f"[1:a]adelay={int(lead * 1000)}|{int(lead * 1000)},apad[vo];"
           f"[vo]asplit[vo1][vo2];"
           f"[2:a]volume={mv},afade=t=in:d=0.6,afade=t=out:st={total - 1.2:.2f}:d=1.2[mu];"
           f"[mu][vo1]sidechaincompress=threshold=0.04:ratio=6:attack=20:release=400[duck];"
           f"[duck][vo2]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}", "-c:v", "libx264", "-preset", "medium",
           "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
           str(final))
    cover = out_dir / f"{deity}.jpg"
    ffmpeg("-ss", f"{min(starts[1] if len(starts) > 1 else 1.0, total - 0.5):.2f}", "-i", str(final),
           "-frames:v", "1", "-q:v", "3", str(cover))
    log.info("reel: %s %.1fs (voice: %s, hero: %s, music: %s)", final.name, total, provider,
             bool(hero_img), music.name)
    return {"video": str(final), "cover": str(cover), "seconds": round(total, 1), "voice": provider,
            "hero": len(hero_img), "music": music.name,
            "credits": images.credit_line(cfg, hero_img) if hero else ""}
