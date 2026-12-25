"""Video assembly: vertical Shorts/Reels and long-form music mixes.

Quality choices:
- scene clips graded (contrast/saturation/sharpen/vignette/film grain) with motion
- crossfade-family transitions timed exactly on scene boundaries, whoosh on each cut
- karaoke captions from real word timings
- voice mastered, music side-chain ducked under voice, final master at -14 LUFS
- encoded x264 'slow' CRF 18 (Shorts are short, so this is cheap)
"""
from __future__ import annotations

import logging
import random
from pathlib import Path

from . import captions, sfx, visuals, voice


class TooLong(Exception):
    """Narration runs past the length cap even after the gentle speed-up."""
    def __init__(self, seconds: float, limit: float):
        super().__init__(f"voice {seconds:.1f}s > cap {limit:.0f}s")
        self.seconds, self.limit = seconds, limit
from .media import duration, ffmpeg

log = logging.getLogger(__name__)
T = 0.35  # transition length (s)
TRANSITION_SETS = [
    ["smoothleft", "smoothright"], ["fade", "dissolve"], ["slideup", "smoothup"],
    ["circleopen", "fade"], ["zoomin", "fade"], ["wipeleft", "wiperight"],
]
FINAL_MASTER = "loudnorm=I=-14:TP=-1.0:LRA=9"


def logo_chain(frame_w: int) -> str:
    """Scale the circular badge to ~11% of frame width, 88% opacity."""
    size = int(frame_w * 0.11) if frame_w < 1500 else int(frame_w * 0.06)
    return f"scale={size}:{size},format=rgba,colorchannelmixer=aa=0.88"


def logo_overlay(frame_w: int) -> str:
    """Channel watermark: always the TOP-RIGHT corner (owner's standing rule), on every format."""
    m = int(frame_w * (0.035 if frame_w < 1500 else 0.025))
    return f"overlay=W-w-{m}:{m}:shortest=1"


def _xfade_graph(n: int, durs: list[float], kinds: list[str]) -> tuple[str, str]:
    if n == 1:
        return "[0:v]null[xv]", "[xv]"
    parts, prev, acc = [], "[0:v]", 0.0
    for k in range(n - 1):
        acc += durs[k]
        tag = f"[x{k}]"
        parts.append(f"{prev}[{k+1}:v]xfade=transition={kinds[k % len(kinds)]}:"
                     f"duration={T}:offset={acc:.3f}{tag}")
        prev = tag
    return ";".join(parts), prev


def render_short(script: dict, cfg, theme: dict, provider: str, voice_name: str,
                 workdir: Path, out_path: Path, music_track: dict | None,
                 pexels_key: str | None, eleven_key: str | None = None,
                 gemini_key: str | None = None, logo: Path | None = None,
                 strict: bool = False) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    w, h, fps = cfg.render.short_width, cfg.render.short_height, cfg.render.fps

    vo, durs, timings = voice.synthesize(script["scenes"], cfg, provider, voice_name,
                                         workdir, eleven_key, gemini_key)
    total = sum(durs)
    limit = float(cfg.render.max_short_seconds)
    if strict and total > limit * 1.05 + 1.5:
        raise TooLong(total, limit)
    if total > limit:
        tempo = min(1.05, total / limit)   # >5% speed-up starts to sound synthetic
        fast = workdir / "voice_fast.wav"
        ffmpeg("-i", str(vo), "-af", f"atempo={tempo:.4f}", "-ar", "48000", str(fast))
        vo = fast
        durs = [d / tempo for d in durs]
        timings = [[(wd, a / tempo, b / tempo) for wd, a, b in sc] for sc in timings]
        log.info("voice %.1fs → sped up %.2fx to %.1fs", total, tempo, sum(durs))
        total = sum(durs)

    n = len(durs)
    lengths = [d + T for d in durs[:-1]] + [durs[-1]]
    clips, stock_credits = visuals.build_scenes(script["scenes"], lengths, cfg, theme,
                                                workdir, pexels_key, script.get("topic", ""),
                                                script.get("visual_topic", ""), gemini_key)
    ass = captions.build_ass(timings, durs, script.get("hook_text", ""), theme, w, h,
                             cfg.render.font, workdir / "captions.ass",
                             end_card=bool(cfg.render.get("end_card", True)) and not cfg.channel.get("end_cta"),
                             share=script.get("share_text", ""),
                             end_cta=cfg.channel.get("end_cta", ""))

    # ── inputs: clips..., voice, [music], sfx...
    args: list[str] = []
    for c in clips:
        args += ["-i", str(c)]
    vi = n
    args += ["-i", str(vo)]
    idx = n + 1
    mi = None
    if music_track:
        args += ["-stream_loop", "-1", "-i", str(music_track["path"])]
        mi, idx = idx, idx + 1
    whooshes = sfx.get("whoosh")
    sfx_inputs = []  # (input index, delay seconds, volume)
    cut_times, acc = [], 0.0
    for d in durs[:-1]:
        acc += d
        cut_times.append(acc)
    for k, ct in enumerate(cut_times):
        args += ["-i", str(whooshes[k % len(whooshes)])]
        sfx_inputs.append((idx, max(0.0, ct - 0.25), 0.28))
        idx += 1
    # first-frame impact: a sub-boom lands with the snap-zoom and the hook text
    args += ["-i", str(sfx.get("impact")[0])]
    sfx_inputs.append((idx, 0.0, 0.55))
    idx += 1
    if script.get("hook_text"):
        args += ["-i", str(sfx.get("pop")[0])]
        sfx_inputs.append((idx, 0.0, 0.3))
        idx += 1

    li = None
    if logo:
        args += ["-loop", "1", "-i", str(logo)]
        li, idx = idx, idx + 1

    kinds = random.choice(TRANSITION_SETS)
    vgraph, vlast = _xfade_graph(n, durs, kinds)
    fc = [vgraph, f"{vlast}ass={ass}[vc]"]
    if li is not None:
        fc.append(f"[{li}:v]{logo_chain(w)}[lg]")
        fc.append(f"[vc][lg]{logo_overlay(w)},format=yuv420p[v]")
    else:
        fc.append("[vc]format=yuv420p[v]")

    mix_inputs = ["[vo]"]
    if mi is not None:
        vol = cfg.music.shorts_music_volume
        fc.append(f"[{vi}:a]aformat=channel_layouts=stereo,asplit=2[vo][sc]")
        fc.append(f"[{mi}:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol},"
                  f"afade=t=in:d=0.8[m]")
        fc.append("[m][sc]sidechaincompress=threshold=0.025:ratio=8:attack=10:release=380:"
                  "makeup=1[md]")
        mix_inputs.append("[md]")
    else:
        fc.append(f"[{vi}:a]aformat=channel_layouts=stereo[vo]")
    for j, (si, delay, vol) in enumerate(sfx_inputs):
        ms = int(delay * 1000)
        fc.append(f"[{si}:a]aresample=48000,aformat=channel_layouts=stereo,volume={vol},"
                  f"adelay={ms}|{ms}[s{j}]")
        mix_inputs.append(f"[s{j}]")
    fc.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0,"
              f"{FINAL_MASTER},afade=t=out:st={max(0, total - 0.5):.2f}:d=0.5[a]")

    ffmpeg(*args, "-filter_complex", ";".join(fc), "-map", "[v]", "-map", "[a]",
           "-t", f"{total:.3f}", "-r", str(fps),
           "-c:v", "libx264", "-preset", cfg.render.preset, "-crf", str(cfg.render.crf),
           "-profile:v", "high", "-pix_fmt", "yuv420p", "-maxrate", "14M", "-bufsize", "28M",
           "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart",
           str(out_path))
    return {"duration": round(duration(str(out_path)), 2), "stock": stock_credits,
            "music": music_track, "transitions": kinds}


# ───────────────────────── long-form music mix ─────────────────────────

def _seamless_loop(src: Path, out: Path, w: int, h: int, max_len: float = 20.0) -> bool:
    """Turn a stock clip into a perfectly seamless loop (end crossfades into start)."""
    d = min(duration(str(src)), max_len)
    if d < 6:
        return False
    xf = min(2.0, d / 4)
    scale = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,"
             f"fps=30,eq=contrast=1.04:brightness=-0.06:saturation=1.08,vignette=PI/5")
    fc = (f"[0:v]{scale},split=2[a][b];"
          f"[a]trim=start={xf}:end={d},setpts=PTS-STARTPTS[body];"
          f"[b]trim=start=0:end={xf},setpts=PTS-STARTPTS[head];"
          f"[body][head]xfade=transition=fade:duration={xf}:offset={d - 2 * xf:.3f},"
          f"format=yuv420p[v]")
    ffmpeg("-i", str(src), "-filter_complex", fc, "-map", "[v]", "-an",
           "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-g", "60", str(out))
    return True


def render_long_mix(tracks: list[dict], minutes: int, title: str, subtitle: str,
                    cfg, theme: dict, workdir: Path, out_path: Path,
                    pexels_key: str | None, visual_query: str,
                    logo: Path | None = None) -> dict:
    workdir.mkdir(parents=True, exist_ok=True)
    w, h = cfg.render.long_width, cfg.render.long_height
    target = minutes * 60
    cf = 4.0  # crossfade between tracks

    order, t, pool = [], 0.0, tracks[:]
    while t < target + cf and pool:
        random.shuffle(pool)
        for tr in pool:
            if order and order[-1] is tr:
                continue
            order.append(tr)
            t += duration(str(tr["path"])) - cf
            if t >= target + cf:
                break

    norm, starts, pos = [], [], 0.0
    for i, tr in enumerate(order):
        p = workdir / f"mix_{i:03d}.wav"
        ffmpeg("-i", str(tr["path"]), "-ar", "48000", "-ac", "2", str(p))
        starts.append(pos)
        pos += duration(str(p)) - cf
        norm.append(p)
    audio = workdir / "mix.m4a"
    a_args = []
    for p in norm:
        a_args += ["-i", str(p)]
    if len(norm) == 1:
        chain, last = "[0:a]anull[c0]", "[c0]"
    else:
        parts, prev = [], "[0:a]"
        for k in range(1, len(norm)):
            parts.append(f"{prev}[{k}:a]acrossfade=d={cf}:c1=tri:c2=tri[c{k}]")
            prev = f"[c{k}]"
        chain, last = ";".join(parts), prev
    ffmpeg(*a_args, "-filter_complex",
           f"{chain};{last}atrim=0:{target},afade=t=in:d=2,afade=t=out:st={target-6}:d=6,"
           f"{FINAL_MASTER}[a]", "-map", "[a]", "-ar", "48000",
           "-c:a", "aac", "-b:a", "256k", str(audio))

    title_ass = captions.build_title_ass(title, subtitle, theme, w, h, cfg.render.font,
                                         workdir / "title.ass", 3600 * 12)
    credit, bg_img, looped = None, None, False
    loop = workdir / "loop.mp4"
    if pexels_key:
        try:
            hit = visuals.find_video(visual_query, pexels_key, 8, set(), orientation="landscape")
            if hit:
                credit = hit
                src = visuals._download(hit["url"], workdir / "loop_src.mp4")
                looped = _seamless_loop(src, loop, w, h)
        except Exception as e:  # noqa: BLE001
            log.warning("loop video failed: %s", e)
        if not looped:
            try:
                ph = visuals.find_photo(visual_query, pexels_key)
                if ph:
                    credit = ph
                    bg_img = visuals._download(ph["url"], workdir / "bg.jpg")
            except Exception as e:  # noqa: BLE001
                log.warning("pexels photo failed: %s", e)

    thumb = out_path.with_name(out_path.stem + "_thumb.jpg")
    if looped:
        titled = workdir / "loop_titled.mp4"
        if logo:
            ffmpeg("-i", str(loop), "-loop", "1", "-i", str(logo), "-filter_complex",
                   f"[0:v]ass={title_ass}[b];[1:v]{logo_chain(w)}[lg];[b][lg]{logo_overlay(w)},"
                   f"format=yuv420p[v]", "-map", "[v]", "-an", "-c:v", "libx264",
                   "-preset", "medium", "-crf", "19", "-g", "60", str(titled))
        else:
            ffmpeg("-i", str(loop), "-vf", f"ass={title_ass}", "-an", "-c:v", "libx264",
                   "-preset", "medium", "-crf", "19", "-g", "60", str(titled))
        ffmpeg("-stream_loop", "-1", "-i", str(titled), "-i", str(audio),
               "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "copy",
               "-t", str(target), "-movflags", "+faststart", str(out_path))
        ffmpeg("-ss", "3", "-i", str(titled), "-frames:v", "1", "-q:v", "2", str(thumb))
        bg_for_teaser = loop
    else:
        if bg_img is None:
            bg_img = workdir / "bg.png"
            ffmpeg("-f", "lavfi", "-i",
                   f"gradients=s={w}x{h}:c0={visuals._hex(theme['bg1'])}:"
                   f"c1={visuals._hex(theme['bg2'])}:d=1", "-frames:v", "1", str(bg_img))
        still = workdir / "still.png"
        base = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
                f"eq=brightness=-0.1,vignette=PI/4,ass={title_ass}")
        if logo:
            ffmpeg("-i", str(bg_img), "-i", str(logo), "-filter_complex",
                   f"[0:v]{base}[b];[1:v]{logo_chain(w)}[lg];[b][lg]{logo_overlay(w)}",
                   "-frames:v", "1", str(still))
        else:
            ffmpeg("-i", str(bg_img), "-vf", base, "-frames:v", "1", str(still))
        ffmpeg("-loop", "1", "-framerate", "1", "-i", str(still), "-i", str(audio),
               "-c:v", "libx264", "-tune", "stillimage", "-preset", "veryfast", "-crf", "20",
               "-pix_fmt", "yuv420p", "-r", "1", "-c:a", "copy",
               "-shortest", "-movflags", "+faststart", str(out_path))
        ffmpeg("-i", str(still), "-q:v", "2", str(thumb))
        bg_for_teaser = bg_img

    # 30-second vertical teaser for Shorts/Reels
    teaser = out_path.with_name(out_path.stem + "_teaser.mp4")
    sw, sh = cfg.render.short_width, cfg.render.short_height
    tass = captions.build_title_ass(title, "full mix on the channel", theme, sw, sh,
                                    cfg.render.font, workdir / "teaser.ass", 30)
    src_args = (["-stream_loop", "-1", "-i", str(bg_for_teaser)] if looped
                else ["-loop", "1", "-framerate", "30", "-i", str(bg_for_teaser)])
    tv = (f"[0:v]scale={int(sw*1.1)}:{int(sh*1.1)}:force_original_aspect_ratio=increase,"
          f"crop={sw}:{sh}:x='(iw-{sw})/2+(iw-{sw})/2*sin(t/6)':y=(ih-{sh})/2,ass={tass}")
    logo_args = []
    if logo:
        logo_args = ["-loop", "1", "-i", str(logo)]
        tv += f"[b];[2:v]{logo_chain(sw)}[lg];[b][lg]{logo_overlay(sw)},format=yuv420p[v]"
    else:
        tv += ",format=yuv420p[v]"
    ffmpeg(*src_args, "-ss", "30", "-i", str(audio), *logo_args,
           "-filter_complex", tv,
           "-map", "[v]", "-map", "1:a", "-t", "30", "-r", "30",
           "-af", "afade=t=in:d=1,afade=t=out:st=28:d=2",
           "-c:v", "libx264", "-preset", "slow", "-crf", "19",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(teaser))

    def stamp(s: float) -> str:
        s = int(s)
        return f"{s//3600}:{(s%3600)//60:02d}:{s%60:02d}" if s >= 3600 else f"{s//60}:{s%60:02d}"

    tracklist = [f"{stamp(s)} {tr['title']}" + (f" — {tr['artist']}" if tr["artist"] else "")
                 for s, tr in zip(starts, order) if s < target]
    return {"tracklist": tracklist, "tracks_used": order[:len(tracklist)], "teaser": teaser,
            "thumbnail": thumb, "visual_credit": credit,
            "duration": round(duration(str(out_path)), 1)}


# ───────────────────────── long-form deep dive (landscape) ─────────────────────────

def render_long_video(script: dict, cfg, theme: dict, provider: str, voice_name: str,
                      workdir: Path, out_path: Path, music_track: dict | None,
                      stock: str | None, eleven_key: str | None = None,
                      gemini_key: str | None = None, logo: Path | None = None) -> dict:
    """Renders each chapter with the Shorts pipeline in 16:9, then joins them.
    Returns chapter timestamps for the description and a thumbnail."""
    from .config import Config, _merge

    workdir.mkdir(parents=True, exist_ok=True)
    chapters = script["chapters"]
    segs, stamps, t, stock_all = [], [], 0.0, []
    for i, ch in enumerate(chapters):
        last = i == len(chapters) - 1
        ccfg = Config(_merge(dict(cfg), {"render": {
            "short_width": cfg.render.long_width, "short_height": cfg.render.long_height,
            "max_short_seconds": 100000, "end_card": last, "preset": "medium"}}))
        part = {"scenes": ch["scenes"], "topic": script["topic"],
                "visual_topic": script.get("visual_topic", ""),
                "hook_text": script.get("thumbnail_text") if i == 0 else ch["title"]}
        seg = workdir / f"chapter_{i:02d}.mp4"
        meta = render_short(part, ccfg, theme, provider, voice_name, workdir / f"ch{i:02d}", seg,
                            music_track, stock, eleven_key, gemini_key, logo)
        stamps.append((t, ch["title"]))
        stock_all += meta["stock"]
        t += meta["duration"]
        segs.append(seg)
        log.info("chapter %d/%d rendered (%.0fs)", i + 1, len(chapters), meta["duration"])
    listfile = workdir / "chapters.txt"
    listfile.write_text("".join(f"file '{p.name}'\n" for p in segs))
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(listfile), "-c", "copy",
           "-movflags", "+faststart", str(out_path))

    # thumbnail: clean footage from the cold open + big bold text (no captions)
    w, h = cfg.render.long_width, cfg.render.long_height
    thumb = out_path.with_name(out_path.stem + "_thumb.jpg")
    src = next(iter(sorted((workdir / "ch00").glob("src_*"))), None) if (workdir / "ch00").exists() else None
    text = (script.get("thumbnail_text") or script["title"]).upper()
    size = int(h * 0.15)
    hi = captions._ass_color(theme["primary"])
    words = text.split()
    half = (len(words) + 1) // 2
    line = captions._esc(" ".join(words[:half])) + "\\N" + "{\\c" + hi + "&}" + captions._esc(" ".join(words[half:]))
    (workdir / "thumb.ass").write_text(f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: T,{cfg.render.font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,-1,0,0,0,100,100,1,0,1,{size//9},{size//14},4,{int(w*0.05)},{int(w*0.05)},0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:10.00,T,,0,0,0,,{line}
""", encoding="utf-8")
    base = (f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
            f"eq=contrast=1.15:saturation=1.3:brightness=-0.08,vignette=PI/4,ass={workdir / 'thumb.ass'}")
    if src is not None and src.suffix == ".mp4":
        ffmpeg("-ss", "2", "-i", str(src), "-frames:v", "1", "-vf", base, "-q:v", "2", str(thumb))
    elif src is not None:
        ffmpeg("-i", str(src), "-frames:v", "1", "-vf", base, "-q:v", "2", str(thumb))
    else:
        ffmpeg("-f", "lavfi", "-i", f"gradients=s={w}x{h}:c0={visuals._hex(theme['bg1'])}:"
               f"c1={visuals._hex(theme['bg2'])}:d=1", "-frames:v", "1", "-vf", base, "-q:v", "2", str(thumb))

    def stamp(s: float) -> str:
        s = int(s)
        return f"{s//3600}:{(s%3600)//60:02d}:{s%60:02d}" if s >= 3600 else f"{s//60}:{s%60:02d}"

    return {"duration": round(duration(str(out_path)), 1), "thumbnail": thumb, "stock": stock_all,
            "chapters": [f"{stamp(s)} {title}" for s, title in stamps]}
