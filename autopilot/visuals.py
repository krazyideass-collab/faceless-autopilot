"""Stock visuals from Pexels (free API) with an animated-gradient fallback."""
from __future__ import annotations

import logging
import random
from pathlib import Path

import requests

from .media import ffmpeg

log = logging.getLogger(__name__)
PEXELS = "https://api.pexels.com"


def _get(url: str, key: str, params: dict) -> dict:
    r = requests.get(url, headers={"Authorization": key}, params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def _download(url: str, out: Path) -> Path:
    with requests.get(url, stream=True, timeout=120) as r:
        r.raise_for_status()
        with open(out, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    return out


def find_video(query: str, key: str, min_secs: float, used: set,
               orientation: str = "portrait") -> dict | None:
    data = _get(f"{PEXELS}/videos/search", key,
                {"query": query, "orientation": orientation, "per_page": 15, "size": "medium"})
    candidates = []
    for v in data.get("videos", []):
        if v["id"] in used or v.get("duration", 0) < min(min_secs, 4):
            continue
        files = [f for f in v.get("video_files", [])
                 if f.get("file_type") == "video/mp4" and f.get("width") and f.get("height")]
        if orientation == "portrait":
            files = [f for f in files if f["height"] > f["width"]]
        # prefer ~1080p, avoid giant 4K downloads
        files.sort(key=lambda f: abs(max(f["width"], f["height"]) - 1920))
        if files:
            candidates.append({"id": v["id"], "url": files[0]["link"],
                               "duration": v["duration"], "page": v.get("url", ""),
                               "author": v.get("user", {}).get("name", "")})
    if not candidates:
        return None
    pick = random.choice(candidates[:5])
    used.add(pick["id"])
    return pick


def find_photo(query: str, key: str, orientation: str = "landscape") -> dict | None:
    data = _get(f"{PEXELS}/v1/search", key,
                {"query": query, "orientation": orientation, "per_page": 15})
    photos = data.get("photos", [])
    if not photos:
        return None
    p = random.choice(photos[:8])
    return {"id": p["id"], "url": p["src"].get("large2x") or p["src"]["original"],
            "page": p.get("url", ""), "author": p.get("photographer", "")}


def _hex(c: str) -> str:
    return "0x" + c.lstrip("#")


def scene_clip(out: Path, secs: float, w: int, h: int, fps: int, theme: dict,
               source: Path | None, crf: int = 18, idx: int = 0) -> None:
    """Render one silent, graded scene clip (normalised for xfade)."""
    common = ["-t", f"{secs:.3f}", "-r", str(fps), "-an", "-c:v", "libx264",
              "-preset", "fast", "-crf", str(max(14, crf - 3)), "-pix_fmt", "yuv420p"]
    # alternate between slow push-in and slow drift so motion never feels static
    if idx % 2 == 0:
        motion = (f"scale={int(w*1.12)}:{int(h*1.12)}:force_original_aspect_ratio=increase,"
                  f"crop={w}:{h}:x='(iw-{w})/2+(iw-{w})/2*sin(t/4)':y='(ih-{h})/2',")
    else:
        motion = (f"scale={int(w*1.12)}:{int(h*1.12)}:force_original_aspect_ratio=increase,"
                  f"crop='{w}+(iw-{w})*(1-min(t/{secs:.2f},1))':'{h}+(ih-{h})*(1-min(t/{secs:.2f},1))'"
                  f":'(iw-ow)/2':'(ih-oh)/2',scale={w}:{h},")
    grade = ("setsar=1,eq=contrast=1.06:brightness=-0.04:saturation=1.15,"
             "unsharp=5:5:0.6:5:5:0.0,vignette=PI/5")
    if source is not None:
        ffmpeg("-stream_loop", "-1", "-i", str(source), "-vf", motion + grade, *common, str(out))
    else:
        src = (f"gradients=s={w}x{h}:c0={_hex(theme['bg1'])}:c1={_hex(theme['bg2'])}"
               f":c2={_hex(theme['accent'])}:nb_colors=3:x0=0:y0=0:x1={w}:y1={h}"
               f":speed=0.015:rate={fps}:d={secs:.3f}")
        ffmpeg("-f", "lavfi", "-i", src, "-vf", "setsar=1,vignette=PI/4",
               *common, str(out))


def build_scenes(scenes: list[dict], lengths: list[float], cfg, theme: dict,
                 workdir: Path, pexels_key: str | None) -> tuple[list[Path], list[dict]]:
    """lengths already include transition overlap."""
    w, h, fps = cfg.render.short_width, cfg.render.short_height, cfg.render.fps
    used: set = set()
    clips, credits = [], []
    for i, (sc, d) in enumerate(zip(scenes, lengths)):
        src = None
        if pexels_key:
            queries = [sc["visual_query"], sc.get("alt_query") or "",
                       " ".join(sc["visual_query"].split()[:2])]
            for q in [q for q in queries if q]:
                try:
                    hit = find_video(q, pexels_key, d, used)
                except Exception as e:  # noqa: BLE001
                    log.warning("pexels failed for %r: %s", q, e)
                    hit = None
                if hit:
                    src = _download(hit["url"], workdir / f"src_{i:02d}.mp4")
                    credits.append(hit)
                    break
        out = workdir / f"scene_{i:02d}.mp4"
        scene_clip(out, d, w, h, fps, theme, src, cfg.render.crf, i)
        clips.append(out)
    return clips, credits
