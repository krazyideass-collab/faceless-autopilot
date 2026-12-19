"""Text-to-speech with word-level timings + broadcast-style voice mastering.

Each scene is voiced separately (exact scene timing); word timings drive the
karaoke-style captions. Providers:
  elevenlabs — best quality, uses /with-timestamps for exact word timing
  edge       — free Microsoft neural voices, WordBoundary events for timing
  tone       — offline test stand-in
"""
from __future__ import annotations

import asyncio
import base64
import re
import logging
from pathlib import Path

import requests

from .media import duration, ffmpeg

log = logging.getLogger(__name__)
GAP = 0.22  # breath between scenes (seconds)
SR = 48000

# Voice chain: rumble cut, mud cut, presence + air lift, gentle de-ess, compression, loudness.
VOICE_MASTER = (
    "highpass=f=75,"
    "equalizer=f=250:t=q:w=1.0:g=-2.5,"
    "equalizer=f=3200:t=q:w=1.2:g=1.5,"
    "equalizer=f=7000:t=q:w=2.0:g=-1.5,"      # tame sibilance
    "equalizer=f=11000:t=h:w=0.7:g=1.5,"       # air
    "acompressor=threshold=-22dB:ratio=2.2:attack=12:release=180:makeup=1.8,"   # gentle: keeps natural dynamics
    "loudnorm=I=-15:TP=-1.5:LRA=7"
)


def resolve_provider(cfg, eleven_key: str | None, gemini_key: str | None = None) -> str:
    p = cfg.voice.provider
    if p == "auto":
        if eleven_key and cfg.voice.get("elevenlabs_voice_ids"):
            return "elevenlabs"
        if gemini_key:
            return "gemini"
        return "edge"
    return p


# ───────────── Gemini TTS: whole script in one natural take ─────────────

GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _pcm_to_wav(pcm: bytes, out: Path, rate: int = 24000) -> None:
    import wave
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


TAG_RE = re.compile(r"\[[a-z ]{2,20}\]\s*")


def tts_direction(cfg) -> str:
    """Audio profile + scene + performance notes (Gemini 3.x TTS prompting structure).
    Short labels without apostrophes, so the model never reads them aloud."""
    v = cfg.voice
    prof = v.get("profile") or {}
    return (f"# AUDIO PROFILE: {prof.get('name', 'Mira')}, {prof.get('persona', 'host of a short science-story channel')}\n"
            f"## SCENE: {prof.get('scene', '').strip()}\n"
            f"### PERFORMANCE\nStyle: {v.gemini_style.strip()}\n"
            f"Pace: {prof.get('pace', 'lively and conversational, slowing down just before each reveal')}\n"
            f"Accent: {prof.get('accent', 'warm Indian English')}\n"
            f"### CONTEXT\n{prof.get('context', 'A 45-second vertical video story told to one friend.')}")


def _wav_seconds(path: Path) -> float:
    import subprocess
    try:
        return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                     "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout)
    except Exception:  # noqa: BLE001
        return 0.0


def _too_long(path: Path, text: str) -> bool:
    """A take far longer than the transcript needs means the model spoke something else too
    (e.g. read the direction notes aloud, 19 Dec Hindi video: 93 s for 91 words)."""
    words = len(TAG_RE.sub("", text).split())
    limit = words / 1.6 + 6          # even slow, pausing speech stays above ~1.6 words/s
    secs = _wav_seconds(path)
    if secs > limit:
        log.warning("TTS take is %.0fs for %d words (limit %.0fs) — model spoke extra content; retrying",
                    secs, words, limit)
        return True
    return False


def _gemini_tts(text: str, voice: str, style: str, key: str, models: list[str], out: Path) -> str:
    errors = []
    tagged = text
    attempts = [m for m in models for _ in range(2)]      # preview TTS sometimes returns empty: retry once
    for i, model in enumerate(attempts + [models[0]]):
        if i == len(attempts):             # last resort: plain transcript, no direction notes at all
            style = ""
        # 2.5 models don't understand inline tags (they'd read them aloud)
        text = TAG_RE.sub("", tagged) if "2.5" in model else tagged
        # 1) current Interactions API
        try:
            r = requests.post(f"{GEMINI_BASE}/interactions",
                              headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                              json={"model": model,
                                    "input": [{"type": "user_input", "content": [{
                                        "type": "text", "text": text,
                                        **({"annotations": [{"type": "speech_metadata", "style": style}]}
                                           if style else {})}]}],
                                    "response_format": {"type": "audio"},
                                    "generation_config": {"speech_config": [{"voice": voice}]}},
                              timeout=300)
            if r.status_code < 400:
                for step in r.json().get("steps", []):
                    for c in step.get("content", []) or []:
                        if c.get("type") == "audio" and c.get("data"):
                            raw = base64.b64decode(c["data"])
                            if raw[:4] == b"RIFF":
                                out.write_bytes(raw)
                            else:
                                _pcm_to_wav(raw, out)
                            if _too_long(out, text):
                                errors.append(f"{model}/interactions spoke extra content")
                                break
                            return model
            errors.append(f"{model}/interactions {r.status_code}: {r.text[:160]}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{model}/interactions {e}")
        # 2) classic generateContent API
        try:
            r = requests.post(f"{GEMINI_BASE}/models/{model}:generateContent", params={"key": key},
                              json={"contents": [{"parts": [{"text": (
                                  "Synthesize speech. Speak ONLY the transcript, never the notes above it.\n\n"
                                  f"{style}\n\n#### TRANSCRIPT\n{text}") if style else text}]}],
                                    "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                                        "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}},
                              timeout=300)
            if r.status_code < 400:
                part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
                raw = base64.b64decode(part["data"])
                rate = 24000
                if "rate=" in part.get("mimeType", ""):
                    rate = int(part["mimeType"].split("rate=")[1].split(";")[0])
                if raw[:4] == b"RIFF":
                    out.write_bytes(raw)
                else:
                    _pcm_to_wav(raw, out, rate)
                if _too_long(out, text):
                    errors.append(f"{model}/generateContent spoke extra content")
                    continue
                return model
            errors.append(f"{model}/generateContent {r.status_code}: {r.text[:160]}")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{model}/generateContent {e}")
    raise RuntimeError("Gemini TTS failed: " + " | ".join(errors))


def _silences(path: Path) -> list[tuple[float, float]]:
    import re
    import subprocess
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af",
                        "silencedetect=noise=-38dB:d=0.18", "-f", "null", "-"],
                       capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", p.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", p.stderr)]
    return list(zip(starts, ends))


def _synthesize_gemini(scenes, cfg, voice_name, workdir, key):
    texts = [sc["narration"].strip() for sc in scenes]
    spoken = [((sc.get("delivery") or "") + " " + sc["narration"].strip()).strip() for sc in scenes]
    raw = workdir / "vo_gemini.wav"
    model = _gemini_tts("\n\n".join(spoken), voice_name, tts_direction(cfg), key,
                        list(cfg.voice.gemini_models), raw)
    log.info("voice: Gemini %s / %s", model, voice_name)
    clean = workdir / "vo_clean.wav"
    # trim leading/trailing silence, keep a short natural tail
    ffmpeg("-i", str(raw), "-af",
           "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
           "silenceremove=start_periods=1:start_threshold=-45dB,areverse,apad=pad_dur=0.35",
           "-ar", str(SR), "-ac", "1", str(clean))
    total = duration(str(clean))
    sil = [s for s in _silences(clean) if s[0] > 0.3 and s[1] < total - 0.2]
    # expected boundaries from text length; snap each to the nearest real pause
    lens = [max(len(t), 1) for t in texts]
    cum, expected = 0, []
    for ln in lens[:-1]:
        cum += ln
        expected.append(total * cum / sum(lens))
    bounds, used = [], set()
    for exp in expected:
        best, bd = None, 1e9
        for i, (a, b) in enumerate(sil):
            mid = (a + b) / 2
            if i in used or (bounds and mid <= bounds[-1] + 0.4):
                continue
            score = abs(mid - exp) - 0.6 * (b - a)  # prefer longer pauses near the expected spot
            if score < bd:
                best, bd = i, score
        if best is not None and abs((sil[best][0] + sil[best][1]) / 2 - exp) < 3.0:
            used.add(best)
            bounds.append((sil[best][0] + sil[best][1]) / 2)
        else:
            bounds.append(max(exp, (bounds[-1] + 0.5) if bounds else exp))
    edges = [0.0] + bounds + [total]
    durs = [edges[i + 1] - edges[i] for i in range(len(texts))]
    timings = []
    for i, t in enumerate(texts):
        a, b = edges[i], edges[i + 1]
        # speech inside the segment: skip pause halves at either side
        lead = next((s[1] - a for s in sil if s[0] <= a + 0.01 <= s[1]), 0.0)
        tail = next((b - s[0] for s in sil if s[0] <= b - 0.01 <= s[1]), 0.15)
        start, end = a + min(lead, 0.4), max(a + 0.3, b - min(tail, 0.5))
        timings.append([(w, start + s0, start + e0) for w, s0, e0 in _words_even(t, end - start)])
    track = workdir / "voice.wav"
    ffmpeg("-i", str(clean), "-af", VOICE_MASTER, "-ar", str(SR), str(track))
    # keep exact total so video and audio stay aligned
    return track, durs, timings


def _words_even(text: str, secs: float) -> list[tuple[str, float, float]]:
    words = text.split()
    weights = [max(len(w), 3) for w in words]
    total, t, out = sum(weights), 0.0, []
    for w, wt in zip(words, weights):
        d = secs * wt / total
        out.append((w, t, t + d))
        t += d
    return out


def _edge(text: str, voice: str, rate: str, out: Path) -> list[tuple[str, float, float]]:
    import edge_tts

    async def go():
        try:
            comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
        except TypeError:  # edge-tts < 7 emits WordBoundary by default
            comm = edge_tts.Communicate(text, voice, rate=rate)
        words = []
        with open(out, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    s = chunk["offset"] / 1e7
                    words.append((chunk["text"], s, s + chunk["duration"] / 1e7))
        return words

    return asyncio.run(go())


def _elevenlabs(text: str, voice_id: str, api_key: str, model: str,
                out: Path) -> list[tuple[str, float, float]]:
    r = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps",
        params={"output_format": "mp3_44100_192"},
        headers={"xi-api-key": api_key, "content-type": "application/json"},
        json={"text": text, "model_id": model,
              "voice_settings": {"stability": 0.45, "similarity_boost": 0.8,
                                 "style": 0.35, "use_speaker_boost": True}},
        timeout=180)
    if r.status_code >= 400:
        raise RuntimeError(f"ElevenLabs {r.status_code}: {r.text[:300]}")
    data = r.json()
    out.write_bytes(base64.b64decode(data["audio_base64"]))
    al = data.get("alignment") or data.get("normalized_alignment") or {}
    chars = al.get("characters", [])
    starts = al.get("character_start_times_seconds", [])
    ends = al.get("character_end_times_seconds", [])
    words, cur, ws, we = [], "", None, None
    for c, s, e in zip(chars, starts, ends):
        if c.isspace():
            if cur:
                words.append((cur, ws, we))
            cur, ws = "", None
            continue
        if ws is None:
            ws = s
        cur += c
        we = e
    if cur:
        words.append((cur, ws, we))
    return words


def _tone(text: str, out: Path) -> list:
    secs = max(1.5, len(text.split()) / 2.7)
    ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:duration={secs:.2f}",
           "-af", "volume=0.05", str(out))
    return []


def synthesize(scenes: list[dict], cfg, provider: str, voice_name: str, workdir: Path,
               eleven_key: str | None = None, gemini_key: str | None = None):
    """Returns (mastered voice.wav, scene durations, per-scene word timings [abs seconds])."""
    if provider == "gemini":
        try:
            return _synthesize_gemini(scenes, cfg, voice_name, workdir, gemini_key)
        except Exception as e:  # noqa: BLE001
            log.warning("Gemini voice failed (%s) — falling back to Edge voice", e)
            provider, voice_name = "edge", cfg.voice.voices[0]
    parts, durs, timings = [], [], []
    t0 = 0.0
    for i, sc in enumerate(scenes):
        text = sc["narration"].strip()
        raw = workdir / f"vo_{i:02d}.mp3"
        words: list = []
        try:
            if provider == "elevenlabs":
                words = _elevenlabs(text, voice_name, eleven_key,
                                    cfg.voice.get("elevenlabs_model", "eleven_multilingual_v2"), raw)
            elif provider == "edge":
                words = _edge(text, voice_name, cfg.voice.rate, raw)
            else:
                raw = workdir / f"tone_{i:02d}.wav"
                _tone(text, raw)
        except Exception as e:  # noqa: BLE001
            if provider == "elevenlabs":  # graceful fallback to free voices
                log.warning("ElevenLabs failed (%s) — falling back to Edge voice", e)
                provider, voice_name = "edge", cfg.voice.voices[0]
                words = _edge(text, voice_name, cfg.voice.rate, raw)
            else:
                raise
        wav = workdir / f"vo_{i:02d}.wav"
        ffmpeg("-i", str(raw), "-af", f"apad=pad_dur={GAP}", "-ar", str(SR), "-ac", "1", str(wav))
        d = duration(str(wav))
        if not words:
            words = _words_even(text, d - GAP)
        timings.append([(w, t0 + s, t0 + e) for w, s, e in words])
        parts.append(wav)
        durs.append(d)
        t0 += d
    listfile = workdir / "vo_list.txt"
    listfile.write_text("".join(f"file '{p.name}'\n" for p in parts))
    track = workdir / "voice.wav"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(listfile), "-af", VOICE_MASTER,
           "-ar", str(SR), str(track))
    return track, durs, timings
