"""Animated burned-in captions (ASS subtitles)."""
from __future__ import annotations

from pathlib import Path



def _ass_color(hex_rgb: str, alpha: str = "00") -> str:
    h = hex_rgb.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alpha}{b}{g}{r}".upper()


def _ts(t: float) -> str:
    t = max(0.0, t)
    hrs, rem = divmod(t, 3600)
    mins, secs = divmod(rem, 60)
    return f"{int(hrs)}:{int(mins):02d}:{secs:05.2f}"


def _chunks(words: list[tuple[str, float, float]], size: int = 3) -> list[list]:
    out, cur = [], []
    for wd in words:
        cur.append(wd)
        if len(cur) >= size or wd[0].endswith((".", "!", "?", ",", ":", ";")):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def _esc(s: str) -> str:
    return s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _end_card(total: float, theme: dict, w: int, h: int, size: int) -> list[str]:
    """LIKE / SHARE / COMMENT pills popping in over the last ~3.2 seconds."""
    start = max(0.0, total - 3.2)
    y = int(h * 0.47)
    colors = [_ass_color(theme["accent"]), _ass_color("#FFFFFF"), _ass_color(theme["primary"])]
    labels = ["LIKE", "SHARE", "COMMENT"]
    xs = [int(w * 0.21), int(w * 0.5), int(w * 0.79)] if h > w else [int(w * 0.35), int(w * 0.5), int(w * 0.65)]
    out = []
    for i, (lab, x, col) in enumerate(zip(labels, xs, colors)):
        t0 = start + i * 0.22
        out.append(
            f"Dialogue: 2,{_ts(t0)},{_ts(total)},Pill,,0,0,0,,"
            f"{{\\an5\\pos({x},{y})\\3c{col}&\\4c{col}&\\fscx40\\fscy40"
            f"\\t(0,160,\\fscx112\\fscy112)\\t(160,260,\\fscx100\\fscy100)}}{lab}")
    return out


def _wrap_pill(text: str, width: int = 24) -> str:
    """Break a sticker line into at most 2 lines on word boundaries (never cut words off)."""
    words, lines, cur = text.split(), [], ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur); cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    if len(lines) > 2:
        lines = [lines[0], " ".join(lines[1:])]
    return "\\N".join(_esc(l) for l in lines)


def build_ass(timings: list[list[tuple[str, float, float]]], scene_durs: list[float],
              hook: str, theme: dict, w: int, h: int, font: str, out: Path,
              end_card: bool = False, share: str = "", end_cta: str = "") -> Path:
    """Karaoke-style captions: 1-3 word groups, the spoken word highlighted + enlarged."""
    primary = _ass_color(theme["primary"])
    accent = _ass_color(theme["accent"])
    size = int(min(w, h) * 0.088) if h > w else int(min(w, h) * 0.075)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,1,0,1,{max(5, size // 10)},4,5,70,70,0,1
Style: Hook,{font},{int(size*0.78)},&H00121212,&H00FFFFFF,{accent},{accent},-1,0,0,0,100,100,1,0,3,{max(12, size // 4)},0,8,80,80,{int(h*0.13)},1
Style: Pill,{font},{int(size*0.52)},&H00121212,&H00FFFFFF,{accent},{accent},-1,0,0,0,100,100,2,0,3,{max(10, size // 5)},0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    if hook:
        # on screen from frame one (no fade-in): starts oversized and slams to size with the impact
        hook_end = min(2.6, scene_durs[0])
        lines.append(f"Dialogue: 1,{_ts(0.0)},{_ts(hook_end)},Hook,,0,0,0,,"
                     f"{{\\fad(0,200)\\fscx135\\fscy135\\t(0,120,\\fscx100\\fscy100)}}{_esc(hook.upper())}")
    cy = int(h * 0.64) if h > w else int(h * 0.83)
    scene_end, t_acc = [], 0.0
    for d in scene_durs:
        t_acc += d
        scene_end.append(t_acc)
    for si, words in enumerate(timings):
        groups = _chunks(words)
        for gi, grp in enumerate(groups):
            # group stays visible until the next group starts (or scene ends)
            g_end = groups[gi + 1][0][1] if gi + 1 < len(groups) else min(grp[-1][2] + 0.35, scene_end[si])
            for wi, (word, ws, we) in enumerate(grp):
                start = ws
                end = grp[wi + 1][1] if wi + 1 < len(grp) else g_end
                if end - start < 0.04:
                    continue
                parts = []
                for wj, (other, _, _) in enumerate(grp):
                    txt = _esc(other.upper())
                    if wj == wi:
                        parts.append(f"{{\\c{primary}&\\fscx112\\fscy112}}{txt}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}")
                    else:
                        parts.append(txt)
                anim = "\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)" if wi == 0 else ""
                pos = f"{{\\an5\\pos({w // 2},{cy}){anim}}}"
                lines.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Cap,,0,0,0,,{pos}{' '.join(parts)}")
    if share and h > w:
        # mid-video "send this to..." sticker: DM sends are the #1 reach signal on Reels/Shorts,
        # and most viewers never reach the end card
        total = sum(scene_durs)
        t0 = total * 0.55
        lines.append(f"Dialogue: 2,{_ts(t0)},{_ts(min(total - 3.5, t0 + 2.8))},Pill,,0,0,0,,"
                     f"{{\\an5\\pos({w // 2},{int(h * 0.30)})\\fscx60\\fscy60\\t(0,160,\\fscx108\\fscy108)"
                     f"\\t(160,260,\\fscx100\\fscy100)\\fad(0,250)}}{_wrap_pill(share.upper())} ➜")
    if end_cta and h > w:
        # last 3 seconds, while the either/or question is spoken: tell viewers exactly what to do
        # (comments and DM shares are what push a Short past its first ~1,000 viewers)
        total = sum(scene_durs)
        t0 = max(0.0, total - 3.2)
        lines.append(f"Dialogue: 2,{_ts(t0)},{_ts(total)},Pill,,0,0,0,,"
                     f"{{\\an5\\pos({w // 2},{int(h * 0.30)})\\fscx60\\fscy60\\t(0,160,\\fscx108\\fscy108)"
                     f"\\t(160,260,\\fscx100\\fscy100)\\fad(150,0)}}" + "\\N".join(_esc(x.strip().upper()[:30]) for x in end_cta.split("|")))
    if end_card:
        lines += _end_card(sum(scene_durs), theme, w, h, size)
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out


def build_title_ass(title: str, subtitle: str, theme: dict, w: int, h: int,
                    font: str, out: Path, duration: float) -> Path:
    """Static title card for long music mixes."""
    size = int(min(w, h) * 0.075)
    accent = _ass_color(theme["primary"])
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: T,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,3,2,2,80,80,{int(h*0.16)},1
Style: S,{font},{int(size*0.5)},{accent},&H00FFFFFF,&H00000000,&H80000000,0,0,0,0,100,100,4,0,1,2,1,2,80,80,{int(h*0.1)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,{_ts(0)},{_ts(duration)},T,,0,0,0,,{_esc(title)}
Dialogue: 0,{_ts(0)},{_ts(duration)},S,,0,0,0,,{_esc(subtitle.upper())}
"""
    out.write_text(header, encoding="utf-8")
    return out
