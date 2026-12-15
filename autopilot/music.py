"""Music library: only tracks you own or are licensed to monetise.

Drop audio files into assets/music/ and list them in assets/music/credits.csv:
file,title,artist,license,attribution,mood,use
(use = shorts | mix | both)
"""
from __future__ import annotations

import csv
import logging
import random
from pathlib import Path

from .config import ROOT

log = logging.getLogger(__name__)
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}


def library(cfg) -> list[dict]:
    lib_dir = ROOT / cfg.music.library_dir
    credits_path = ROOT / cfg.music.credits_file
    credits = {}
    if credits_path.exists():
        with open(credits_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("file"):
                    credits[row["file"].strip()] = row
    tracks = []
    for p in sorted(lib_dir.glob("*")) if lib_dir.exists() else []:
        if p.suffix.lower() not in AUDIO_EXT:
            continue
        meta = credits.get(p.name)
        if meta is None:
            log.warning("music: %s has no row in credits.csv — skipped (licence unknown)", p.name)
            continue
        tracks.append({"path": p, "title": meta.get("title") or p.stem,
                       "artist": meta.get("artist", ""), "license": meta.get("license", ""),
                       "attribution": (meta.get("attribution") or "").strip(),
                       "mood": (meta.get("mood") or "").strip().lower(),
                       "use": (meta.get("use") or "both").strip().lower()})
    return tracks


def pick_bed(cfg, recent_files: list[str], mood: str = "") -> dict | None:
    """Background track for a Short: matches the script's mood, avoids recent repeats."""
    tracks = [t for t in library(cfg) if t["use"] in ("both", "shorts", "")]
    if not tracks:
        return None
    mood_hits = [t for t in tracks if mood and mood.lower() in t["mood"]]
    pool = mood_hits or tracks
    fresh = [t for t in pool if t["path"].name not in recent_files] or pool
    return random.choice(fresh)


def mix_tracks(cfg) -> list[dict]:
    return [t for t in library(cfg) if t["use"] in ("both", "mix", "")]


def attribution_block(tracks: list[dict]) -> str:
    lines = [t["attribution"] for t in tracks if t.get("attribution")]
    return ("\n\nCredits:\n" + "\n".join(dict.fromkeys(lines))) if lines else ""
