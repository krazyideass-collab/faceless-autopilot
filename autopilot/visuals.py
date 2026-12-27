"""Stock visuals from Pixabay or Pexels (free APIs) with an animated-gradient fallback."""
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
    """Download with polite retries: long videos fetch 60+ clips and stock sites rate-limit (429)."""
    import time
    for attempt in range(4):
        r = requests.get(url, timeout=120, stream=True, headers={"User-Agent": "IronAgoraAutopilot/1.0"})
        if r.status_code == 429 and attempt < 3:
            time.sleep(8 * (attempt + 1))
            continue
        r.raise_for_status()
        with open(out, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
        return out
    return out


PIXABAY = "https://pixabay.com/api"


def _split(source: str) -> tuple[str, str]:
    """source is 'pixabay:KEY' or 'pexels:KEY' (a bare key means Pexels)."""
    if ":" in source and source.split(":", 1)[0] in ("pixabay", "pexels"):
        prov, key = source.split(":", 1)
        return prov, key
    return "pexels", source


def find_video(query: str, source: str, min_secs: float, used: set,
               orientation: str = "portrait") -> dict | None:
    prov, key = _split(source)
    if prov == "pixabay":
        return _pixabay_video(query, key, min_secs, used, orientation)
    return _pexels_video(query, key, min_secs, used, orientation)


def find_photo(query: str, source: str, orientation: str = "landscape") -> dict | None:
    prov, key = _split(source)
    if prov == "pixabay":
        r = requests.get(f"{PIXABAY}/", params={
            "key": key, "q": query[:100], "image_type": "photo", "safesearch": "true",
            "orientation": "horizontal" if orientation == "landscape" else "vertical",
            "per_page": 20, "min_width": 1920}, timeout=30)
        r.raise_for_status()
        hits = r.json().get("hits", [])
        if not hits:
            return None
        h = random.choice(hits[:8])
        return {"id": h["id"], "url": h["largeImageURL"], "page": h.get("pageURL", ""),
                "author": h.get("user", ""), "source": "Pixabay"}
    return _pexels_photo(query, key, orientation)


def _pixabay_video(query: str, key: str, min_secs: float, used: set,
                   orientation: str) -> dict | None:
    r = requests.get(f"{PIXABAY}/videos/", params={
        "key": key, "q": query[:100], "safesearch": "true", "per_page": 30,
        "video_type": "film"}, timeout=30)
    r.raise_for_status()
    portrait, landscape = [], []
    for v in r.json().get("hits", []):
        if v["id"] in used or v.get("duration", 0) < min(min_secs, 4):
            continue
        vids = v.get("videos", {})
        # pick ~1080p rendition; avoid huge 4K downloads
        options = [vids.get(k) for k in ("large", "medium") if vids.get(k, {}).get("url")]
        options = [o for o in options if o.get("width")]
        if not options:
            continue
        options.sort(key=lambda o: abs(max(o["width"], o["height"]) - 1920))
        f = options[0]
        hit = {"id": v["id"], "url": f["url"], "duration": v["duration"],
               "page": v.get("pageURL", ""), "author": v.get("user", ""), "source": "Pixabay"}
        (portrait if f["height"] > f["width"] else landscape).append(hit)
    want = portrait if orientation == "portrait" else landscape
    pool = (want or portrait + landscape)[:6]
    if not pool:
        return None
    pick = random.choice(pool)
    used.add(pick["id"])
    return pick


def _pexels_video(query: str, key: str, min_secs: float, used: set,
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


def _pexels_photo(query: str, key: str, orientation: str = "landscape") -> dict | None:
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


def _jumpcut_filter(secs: float, w: int, h: int, cut: float, offset: float, grade: str) -> tuple[str, int]:
    """Fast-paced jump cuts inside one scene: different moments of the same footage with
    alternating punch-in framing (top Shorts run 5-7 cuts per 10 s)."""
    k = max(2, round(secs / cut))
    seg = secs / k
    framings = [(1.0, 0.5), (1.18, 0.35), (1.08, 0.65), (1.25, 0.5)]
    parts, labels = [], []
    for j in range(k):
        z, fx = framings[j % len(framings)]
        start = offset + j * seg * 1.6          # jump forward in the footage each cut
        parts.append(f"[0:v]trim=start={start:.2f}:duration={seg + 0.05:.3f},setpts=PTS-STARTPTS,"
                     f"scale={int(w * z)}:{int(h * z)}:force_original_aspect_ratio=increase,"
                     f"crop={w}:{h}:(iw-{w})*{fx}:(ih-{h})/2,{grade}[v{j}]")
        labels.append(f"[v{j}]")
    return ";".join(parts) + f";{''.join(labels)}concat=n={k}:v=1:a=0[out]", k


def _snap(w: int, h: int, secs: float = 0.45, amount: float = 0.35) -> str:
    """Opening snap-zoom: frame one starts punched-in and snaps out to full frame (ease-out),
    a motion pattern-interrupt for the swipe decision in the first second."""
    z = f"(1+{amount}*pow(max(0,1-t/{secs}),2))"
    return (f"scale=w='trunc({w}*{z}/2)*2':h='trunc({h}*{z}/2)*2':eval=frame,"
            f"crop={w}:{h}:(iw-{w})/2:(ih-{h})/2,setsar=1")


def _brightness(src: Path) -> float | None:
    """Average brightness (0-255) of a few frames of a clip or photo."""
    import re
    import subprocess
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-t", "12", "-i", str(src), "-vf",
                        "fps=1,scale=160:-2,signalstats,metadata=print:key=lavfi.signalstats.YAVG",
                        "-an", "-f", "null", "-"], capture_output=True, text=True)
    vals = [float(v) for v in re.findall(r"YAVG=([\d.]+)", r.stderr)]
    return sum(vals) / len(vals) if vals else None


def _illustrated(out: Path, secs: float, w: int, h: int, fps: int, source: Path, idx: int,
                 fx: list[str], grade: str, common: list[str]) -> None:
    """Bring an illustrated still to life: camera move + drifting fog + candle flicker (+ shake)."""
    n = max(2, int(round(secs * fps)))
    S = 1.5   # work on a larger canvas so the slow camera move stays smooth
    Wb, Hb = int(w * S), int(h * S)
    moves = [  # zoom in / pan right / zoom out / pan up  (zoompan: evaluated per frame)
        f"zoompan=z='1+0.18*on/{n}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'",
        f"zoompan=z=1.15:x='(iw-iw/zoom)*on/{n}':y='(ih-ih/zoom)/2'",
        f"zoompan=z='1.18-0.18*on/{n}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'",
        f"zoompan=z=1.15:x='(iw-iw/zoom)/2':y='(ih-ih/zoom)*(1-on/{n})'",
    ]
    move = moves[idx % len(moves)] + f":d={n}:s={w}x{h}:fps={fps}"
    shake = ("," + f"crop={w - 24}:{h - 14}:'12+10*sin(t*41)':'7+6*sin(t*53)',scale={w}:{h}") if "shake" in fx else ""
    flicker = ",eq=brightness='0.035*sin(t*17)*sin(t*5.3)':eval=frame" if "flicker" in fx else ""
    qw, qh = w // 4, h // 4   # fog is made at quarter size, then scaled up (cheap)
    fc = (f"[0:v]scale={Wb}:{Hb}:force_original_aspect_ratio=increase,crop={Wb}:{Hb},{move},"
          f"{grade}{flicker}{shake},format=yuv420p[base];"
          f"color=c=0x8a9bb0:s={qw * 2}x{qh}:r={fps}:d={secs:.3f},noise=alls=100:allf=t,gblur=sigma=14,"
          f"crop={qw}:{qh}:'mod(t*11,{qw})':0,scale={w}:{h},format=yuva420p,"
          f"colorchannelmixer=aa={0.16 if 'fog' in fx else 0.0}[fog];"
          f"[base][fog]overlay=0:0:shortest=1,format=yuv420p[out]")
    ffmpeg("-i", str(source), "-filter_complex", fc,
           "-map", "[out]", *common, str(out))


def scene_clip(out: Path, secs: float, w: int, h: int, fps: int, theme: dict,
               source: Path | None, crf: int = 18, idx: int = 0, is_photo: bool = False,
               offset: float = 0.0, cut_every: float = 0.0, fx: list[str] | None = None) -> None:
    """Render one silent, graded scene clip (normalised for xfade)."""
    common = ["-t", f"{secs:.3f}", "-r", str(fps), "-an", "-c:v", "libx264",
              "-preset", "fast", "-crf", str(max(14, crf - 3)), "-pix_fmt", "yuv420p"]
    # photos always get a slow push-in (Ken Burns); videos alternate push-in and drift
    if idx % 2 == 0 and not is_photo:
        motion = (f"scale={int(w*1.12)}:{int(h*1.12)}:force_original_aspect_ratio=increase,"
                  f"crop={w}:{h}:x='(iw-{w})/2+(iw-{w})/2*sin(t/4)':y='(ih-{h})/2',")
    else:
        zoom = 1.18 if is_photo else 1.12
        motion = (f"scale={int(w*zoom)}:{int(h*zoom)}:force_original_aspect_ratio=increase,"
                  f"crop='{w}+(iw-{w})*(1-min(t/{secs:.2f},1))':'{h}+(ih-{h})*(1-min(t/{secs:.2f},1))'"
                  f":'(iw-ow)/2':'(ih-oh)/2',scale={w}:{h},")
    grade = ("setsar=1,eq=contrast=1.06:brightness=-0.04:saturation=1.15,"
             "unsharp=5:5:0.6:5:5:0.0,vignette=PI/5")
    if w > h:   # long videos: film look - teal/orange grade, soft grain, 2.39:1 letterbox
        bar = max(0, int((h - w / 2.39) / 2))
        grade = ("setsar=1,colorbalance=rs=-0.06:gs=-0.01:bs=0.07:rm=0.02:bm=0.0:rh=0.07:gh=0.02:bh=-0.06,"
                 "eq=contrast=1.10:brightness=-0.03:saturation=1.08:gamma=0.97,unsharp=5:5:0.5:5:5:0.0,"
                 "noise=alls=6:allf=t+u,vignette=PI/4.5,"
                 f"drawbox=x=0:y=0:w=iw:h={bar}:color=black:t=fill,"
                 f"drawbox=x=0:y=ih-{bar}:w=iw:h={bar}:color=black:t=fill")
    snap = ("," + _snap(w, h)) if idx == 0 else ""
    if source is not None and is_photo and fx is not None:
        _illustrated(out, secs, w, h, fps, source, idx, fx, grade, common)
        return
    if source is not None and is_photo:
        ffmpeg("-loop", "1", "-framerate", str(fps), "-i", str(source), "-vf", motion + grade + snap,
               *common, str(out))
    elif source is not None and cut_every and secs >= 2 * cut_every:
        fc, _ = _jumpcut_filter(secs, w, h, cut_every, 0.0, grade)
        if snap:
            fc = fc[:-len("[out]")] + "[pre];[pre]" + snap[1:] + "[out]"
        ffmpeg("-stream_loop", "-1", "-ss", f"{offset:.2f}", "-i", str(source),
               "-filter_complex", fc, "-map", "[out]", *common, str(out))
    elif source is not None:
        ffmpeg("-stream_loop", "-1", "-ss", f"{offset:.2f}", "-i", str(source),
               "-vf", motion + grade + snap, *common, str(out))
    else:
        src = (f"gradients=s={w}x{h}:c0={_hex(theme['bg1'])}:c1={_hex(theme['bg2'])}"
               f":c2={_hex(theme['accent'])}:nb_colors=3:x0=0:y0=0:x1={w}:y1={h}"
               f":speed=0.015:rate={fps}:d={secs:.3f}")
        ffmpeg("-f", "lavfi", "-i", src, "-vf", "setsar=1,vignette=PI/4", *common, str(out))


def build_scenes(scenes: list[dict], lengths: list[float], cfg, theme: dict,
                 workdir: Path, source: str | None, topic: str = "", visual_topic: str = "",
                 gemini_key: str | None = None) -> tuple[list[Path], list[dict]]:
    """lengths already include transition overlap. Each scene gets footage matched to its line."""
    from . import matcher

    w, h, fps = cfg.render.short_width, cfg.render.short_height, cfg.render.fps
    models = [cfg.llm.get("gemini_model", "gemini-flash-latest")] + list(
        cfg.llm.get("gemini_fallback_models") or ["gemini-flash-lite-latest"])
    picks = (matcher.choose_all(scenes, topic, visual_topic, source, lengths, gemini_key, models,
                                  "portrait" if h > w else "landscape")
             if source else [None] * len(scenes))
    clips, credits, got = [], [], []   # got: (path, is_photo) of matched footage for reuse
    for i, (sc, d, pick) in enumerate(zip(scenes, lengths, picks)):
        src, is_photo, offset = None, False, 0.0
        if sc.get("image_path") and Path(sc["image_path"]).exists():     # our own illustration
            src, is_photo, pick = Path(sc["image_path"]), True, None
            got.append((src, True))
        if pick and any(b in (pick.get("tags") or "").lower() for b in ("chroma", "green screen", "greenscreen", "subscribe")):
            log.info("scene %d: skipping green-screen/promo clip %s", i + 1, pick.get("id"))
            pick = None
        if pick:
            ext = ".mp4" if pick["kind"] == "video" else ".jpg"
            try:
                src = _download(pick["url"], workdir / f"src_{i:02d}{ext}")
                is_photo = pick["kind"] == "photo"
                lum = _brightness(src)
                if lum is not None and lum < 38:      # mostly black (night sky, dark room): viewers see nothing
                    log.info("scene %d: clip %s too dark (avg %.0f/255) — not used", i + 1, pick["id"], lum)
                    raise ValueError("too dark")
                credits.append(pick)
                got.append((src, is_photo))
                log.info("scene %d: %s %s [%s] ← %r", i + 1, pick["kind"], pick["id"],
                         pick["tags"][:50], sc.get("visual_query"))
            except Exception as e:  # noqa: BLE001
                log.warning("download failed: %s", e)
                src = None
        if src is None and not got and source:      # nothing yet: a real photo of the subject beats a gradient
            try:
                from . import matcher
                ph = [c for c in matcher.search(visual_topic or topic, source, "photo",
                                                "portrait" if h > w else "landscape") if c.get("url")][:1]
                if ph:
                    src, is_photo = _download(ph[0]["url"], workdir / f"src_{i:02d}.jpg"), True
                    credits.append(ph[0])
                    got.append((src, True))
                    log.info("scene %d: subject photo %s", i + 1, ph[0].get("id"))
            except Exception as e:  # noqa: BLE001
                log.info("subject photo fallback failed: %s", e)
        if src is None and got:
            src, is_photo = got[i % len(got)]
            offset = 0.0 if is_photo else 3.0
            log.info("scene %d: reusing on-topic footage", i + 1)
        out = workdir / f"scene_{i:02d}.mp4"
        scene_clip(out, d, w, h, fps, theme, src, cfg.render.crf, i, is_photo, offset,
                   fx=sc.get("fx") if sc.get("image_path") else None,
                   cut_every=
                   float(cfg.render.get("cut_every_seconds", 0) or 0) if h > w
                   else float(cfg.render.get("long_cut_every_seconds", 0) or 0))   # long videos: fresh shot every ~4 s
        clips.append(out)
    return clips, credits
