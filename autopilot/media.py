"""Small ffmpeg/ffprobe helpers."""
from __future__ import annotations

import json
import logging
import subprocess

log = logging.getLogger(__name__)


def run(cmd: list[str]) -> None:
    log.debug("ffmpeg: %s", " ".join(cmd))
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(cmd[:6])}...\n{p.stderr[-1500:]}")


def duration(path: str) -> float:
    p = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        capture_output=True, text=True, check=True)
    return float(json.loads(p.stdout)["format"]["duration"])


def ffmpeg(*args: str) -> None:
    run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args])
