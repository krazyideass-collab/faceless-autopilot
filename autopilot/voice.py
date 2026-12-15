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
    "equalizer=f=3200:t=q:w=1.2:g=2.5,"
    "equalizer=f=7000:t=q:w=2.0:g=-1.5,"      # tame sibilance
    "equalizer=f=11000:t=h:w=0.7:g=1.5,"       # air
    "acompressor=threshold=-20dB:ratio=3.5:attack=4:release=90:makeup=2.5,"
    "loudnorm=I=-15:TP=-1.5:LRA=7"
)


def resolve_provider(cfg, eleven_key: str | None) -> str:
    p = cfg.voice.provider
    if p == "auto":
        return "elevenlabs" if eleven_key and cfg.voice.get("elevenlabs_voice_ids") else "edge"
    return p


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
               eleven_key: str | None = None):
    """Returns (mastered voice.wav, scene durations, per-scene word timings [abs seconds])."""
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
