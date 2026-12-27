"""Pre-upload checker: nothing incomplete or broken goes out.

Every video is checked just before it is published (YouTube, Instagram, Facebook).
If any check fails, the upload is blocked, the post is marked "blocked by checker"
and the owner is told on Telegram. All checks are free (ffmpeg/ffprobe + text rules).
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
from pathlib import Path

log = logging.getLogger("autopilot")

PLACEHOLDER = re.compile(r"\b(TODO|TBD|lorem ipsum|placeholder|INSERT|XXX)\b|\{\{|\}\}|<[a-z_]+>|\bEpisode N\b",
                         re.I)


def _probe(video: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(video)],
                       capture_output=True, text=True)
    return json.loads(r.stdout or "{}")


def _ff_stderr(video: Path, filt: str, audio: bool = False) -> str:
    args = ["ffmpeg", "-hide_banner", "-nostats", "-i", str(video)]
    args += (["-af", filt, "-vn"] if audio else ["-vf", filt, "-an"]) + ["-f", "null", "-"]
    return subprocess.run(args, capture_output=True, text=True).stderr


def _spans(text: str, key: str) -> list[float]:
    return [float(x) for x in re.findall(rf"{key}:\s*([\d.]+)", text)]


def check(video: Path, title: str, description: str, script: dict | None = None,
          short_max: float = 61.0) -> list[str]:
    """Return a list of problems; empty list = OK to publish."""
    p: list[str] = []
    if not video.exists() or video.stat().st_size < 200_000:
        return [f"video file missing or tiny ({video.name})"]
    info = _probe(video)
    vs = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    au = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not vs:
        return ["no video track"]
    if not au:
        p.append("no audio track")
    dur = float(info.get("format", {}).get("duration") or 0)
    w, h = int(vs[0].get("width", 0)), int(vs[0].get("height", 0))
    vertical = h > w
    if vertical:
        if (w, h) != (1080, 1920):
            p.append(f"Short is {w}x{h}, expected 1080x1920")
        if not 12 <= dur <= short_max:
            p.append(f"Short length {dur:.1f}s outside 12-{short_max:.0f}s")
    else:
        if (w, h) != (1920, 1080):
            p.append(f"long video is {w}x{h}, expected 1920x1080")
        if dur < 180:
            p.append(f"long video only {dur:.0f}s (min 180s)")

    # sound: present, loud enough, no long dead air
    if au:
        vol = _ff_stderr(video, "volumedetect", audio=True)
        m = re.search(r"mean_volume:\s*(-?[\d.]+)", vol)
        if m and float(m.group(1)) < -40:
            p.append(f"audio almost silent (mean {m.group(1)} dB)")
        sil = _ff_stderr(video, "silencedetect=n=-45dB:d=2", audio=True)
        longest = max(_spans(sil, "silence_duration") or [0])
        if longest > (4 if vertical else 8):
            p.append(f"dead air of {longest:.1f}s")
    # picture: no black screens, no frozen picture
    blk = _ff_stderr(video, "blackdetect=d=0.4:pix_th=0.06")
    starts = _spans(blk, "black_start")
    black = sum(_spans(blk, "black_duration"))
    if starts and starts[0] < 0.3:
        p.append("video opens on a black frame")
    if black > max(1.5, dur * 0.06):
        spans = ", ".join(f"{a:.0f}s+{b:.0f}s" for a, b in zip(starts, _spans(blk, "black_duration"))[:6])
        p.append(f"{black:.1f}s of black screen (at {spans})")
        snap_frames(video, [a + b / 2 for a, b in zip(starts, _spans(blk, "black_duration"))][:4])
    frz = _ff_stderr(video, "freezedetect=n=0.003:d=6")
    longest_freeze = max(_spans(frz, "freeze_duration") or [0])
    if longest_freeze > (8 if vertical else 20):
        p.append(f"picture frozen for {longest_freeze:.1f}s")

    # text: title, description, script complete
    if not title or len(title.strip()) < 8:
        p.append("title missing or too short")
    if len(title) > 100:
        p.append(f"title too long for YouTube ({len(title)} chars)")
    if not description or len(description.strip()) < 30:
        p.append("description missing or too short")
    for label, txt in (("title", title), ("description", description)):
        if txt and PLACEHOLDER.search(txt):
            p.append(f"placeholder text in {label}: '{PLACEHOLDER.search(txt).group(0)}'")
    if script:
        scenes = script.get("scenes") or [s for c in script.get("chapters", []) for s in c.get("scenes", [])]
        empty = [i + 1 for i, s in enumerate(scenes) if len((s.get("narration") or "").split()) < 2]
        if not scenes:
            p.append("script has no scenes")
        elif empty:
            p.append(f"script scenes without narration: {empty[:5]}")
        body = " ".join(s.get("narration", "") for s in scenes)
        if PLACEHOLDER.search(body):
            p.append(f"placeholder text in narration: '{PLACEHOLDER.search(body).group(0)}'")
        if scenes and not re.search(r"[.!?।…\"'”)]\s*$", scenes[-1].get("narration", "").strip()):
            p.append("last line looks cut off (no ending punctuation)")
        if not vertical and len(script.get("chapters", [])) < 2:
            p.append("long video has fewer than 2 chapters")
    return p


def snap_frames(video: Path, times: list[float]) -> None:
    """Save a still from each problem spot so the cause can be seen later (data/qa/)."""
    d = Path("data/qa")
    d.mkdir(parents=True, exist_ok=True)
    for t in times:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", "scale=480:-2", str(d / f"{video.stem}_{int(t):04d}s.jpg")])


def load_script(video: Path) -> dict | None:
    j = video.with_suffix(".json")
    try:
        return json.loads(j.read_text()).get("script")
    except Exception:  # noqa: BLE001
        return None
