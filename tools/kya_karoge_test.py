"""One TEST "Kya karoge?" Hinglish Short for the owner's approval (27 Dec 2026).

Format learned from the owner's reference: a time, a place, a danger and a two-way choice, then the
real safety steps. Illustrated look (free: Gemini image if the free tier allows it, else SD-Turbo on
the CPU), three voices (narrator + two characters, one free Gemini TTS take per line, Edge as backup)
and our own generated sound effects. The pre-upload checker (autopilot/qa.py) runs on the result.

It never uploads or posts anywhere. The finished video goes only to the owner's private Telegram
chat with @IronAgoraYT_bot, and only if the checker passes. No pipeline default is changed.
Usage: python tools/kya_karoge_test.py            (TEST_OFFLINE=1: tone voice + flat images, no keys)
"""
from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.getcwd())
import requests  # noqa: E402

from autopilot import music, qa, render, sfx, voice  # noqa: E402
from autopilot.media import duration, ffmpeg  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("kya_karoge")
OFFLINE = os.environ.get("TEST_OFFLINE") == "1"
OUT = Path("output/kya_karoge")
WORK = OUT / "_work"

TITLE = "Raat 11 Baje Ghar Mein Gas Ki Smell: Light Jalaoge Ya Nahi? | Kya Karoge? #shorts"

# Same two characters in every picture, so the story reads as one family.
ROHAN = "Rohan, an Indian man in his early 30s, short black hair, light stubble, grey t-shirt"
PRIYA = "Priya, an Indian woman in her late 20s, long black hair in a braid, maroon kurta"
STYLE = ("2D cartoon animation still, Indian animated web series look, bold clean outlines, flat cel "
         "shading, expressive faces, deep blue night colour grade with warm amber highlights, "
         "vertical 9:16 composition, no text, no letters, no watermark")

SPEAKERS = {
    "narrator": {"gemini": "Charon", "edge": ("en-IN-PrashantNeural", "+4%", "-6Hz"),
                 "style": ("# AUDIO PROFILE: Vikram, 35, narrator of a hugely popular Hindi safety-story channel\n"
                           "## SCENE: A dark studio late at night, mic close, telling a tense true-to-life story.\n"
                           "### PERFORMANCE\nStyle: Gripping and urgent, natural spoken Hinglish with a native "
                           "Hindi accent, drops low and slow before the question, clear and firm on the safety steps.\n"
                           "Pace: quick through the build-up, a beat of pause before each question")},
    "rohan": {"gemini": "Fenrir", "edge": ("en-IN-PrashantNeural", "+12%", "+8Hz"),
              "style": ("# AUDIO PROFILE: Rohan, 32, a young husband in Delhi\n## SCENE: His flat at night, "
                        "just woken up, smells something odd in the kitchen.\n### PERFORMANCE\nStyle: Startled, "
                        "real panic, fast natural Hinglish, native Hindi accent, slightly breathless")},
    "priya": {"gemini": "Aoede", "edge": ("en-IN-NeerjaNeural", "+8%", "+0Hz"),
              "style": ("# AUDIO PROFILE: Priya, 29, his wife\n## SCENE: Standing at the kitchen door at night, "
                        "scared.\n### PERFORMANCE\nStyle: Worried and urgent, natural Hinglish, native Hindi "
                        "accent, half whispering")},
}

# narration = Roman Hinglish caption text; delivery = Gemini 3.x voice tag (stripped for older models)
SCENES = [
    {"speaker": "narrator", "delivery": "[tense]",
     "narration": "Raat ke gyaarah baje. Kitchen se ajeeb si smell aa rahi hai.",
     "image": "a dark Indian apartment kitchen at night, gas stove and red LPG cylinder, faint greenish haze in the air, moonlight through a closed window",
     "fx": ["fog"], "sfx": [("hiss", 0.0, 0.16)]},
    {"speaker": "priya", "delivery": "[whispering, worried]",
     "narration": "Rohan... ye gas ki smell hai na?",
     "image": f"{PRIYA} standing at a dark kitchen doorway at night, covering her nose with her dupatta, worried face",
     "fx": ["fog"], "sfx": [("hiss", 0.0, 0.12)]},
    {"speaker": "rohan", "delivery": "[panicked]",
     "narration": "Ruko, main light jalaake dekhta hoon!",
     "image": f"{ROHAN} in a dark hallway at night reaching his hand towards a white wall light switch, anxious face",
     "fx": ["fog", "flicker"], "sfx": [("hiss", 0.0, 0.10), ("riser", 0.4, 0.45)]},
    {"speaker": "narrator", "delivery": "[urgent, then low]",
     "narration": "Ruko! Ab aap batao: light jalaoge, ya andhere mein hi kuch karoge?",
     "image": "dramatic close-up of a man's finger one centimetre from a white light switch on a dark wall, blue night light",
     "fx": ["fog", "shake"], "sfx": [("impact", 0.0, 0.5), ("heartbeat", 0.3, 0.55)]},
    {"speaker": "narrator", "delivery": "[serious]",
     "narration": "Switch dabate hi andar ek chhoti si spark banti hai. Gas bhare kamre mein wahi sabse bada khatra hai.",
     "image": "macro view inside a light switch showing a tiny bright electric spark, dark blue background, glowing amber spark",
     "fx": ["flicker"], "sfx": [("spark", 0.9, 0.45), ("heartbeat", 0.0, 0.35)]},
    {"speaker": "narrator", "delivery": "[firm, clear]",
     "narration": "Sahi tareeka: koi bhi switch mat chhuo, na on, na off.",
     "image": f"{ROHAN} pulling his hand back from the light switch, relieved realisation on his face, dark hallway",
     "fx": [], "sfx": []},
    {"speaker": "narrator", "delivery": "[firm, clear]",
     "narration": "Saare darwaze aur khidkiyan khol do, aur cylinder ka regulator band karo.",
     "image": f"{ROHAN} opening a kitchen window at night, curtains blowing, {PRIYA} turning off the regulator knob on a red LPG cylinder",
     "fx": [], "sfx": [("whoosh", 0.3, 0.35)]},
    {"speaker": "priya", "delivery": "[urgent]",
     "narration": "Phone bhi andar mat chalao. Chalo, bahar chalo!",
     "image": f"{PRIYA} pulling {ROHAN} by the hand out of the front door of their flat into a lit building corridor",
     "fx": [], "sfx": []},
    {"speaker": "narrator", "delivery": "[clear]",
     "narration": "Bahar jaakar LPG emergency helpline, ek nau shoonya chhe, yaani 1906 pe call karo.",
     "image": f"{ROHAN} outside the apartment building at night calling on his phone, {PRIYA} beside him, street light",
     "fx": [], "sfx": [("ring", 0.6, 0.16)]},
    {"speaker": "narrator", "delivery": "[warm]",
     "narration": "Aap hote toh kya karte? Comment mein batao, aur ye video ghar walon ko zaroor bhejo.",
     "image": f"{ROHAN} and {PRIYA} standing safe together outside their building at night, relieved smiles, warm street light",
     "fx": [], "sfx": []},
]

DESCRIPTION = (
    "Raat 11 baje ghar mein gas ki smell aaye toh kya karoge? Light jalaoge ya nahi?\n\n"
    "LPG leak hone par sahi tareeka:\n"
    "1. Koi bhi bijli ka switch mat chhuo (na on, na off).\n"
    "2. Darwaze aur khidkiyan khol do.\n"
    "3. Cylinder ka regulator band karo.\n"
    "4. Ghar ke andar phone, lighter ya maachis mat chalao.\n"
    "5. Bahar jaakar LPG emergency helpline 1906 pe call karo.\n\n"
    "Comment karo: aap kya karte? Aur ye video ghar walon ko bhejo.\n\n"
    "#gasleak #lpgsafety #kyakaroge #safetytips #hindi #shorts"
)


# ───────────── pictures ─────────────

def _gemini_image(prompt: str, out: Path) -> bool:
    for key in (os.environ.get("GEMINI_API_KEY"), os.environ.get("GEMINI_API_KEY_2")):
        if not key:
            continue
        for model in ("gemini-2.5-flash-image", "gemini-2.0-flash-preview-image-generation"):
            try:
                r = requests.post(f"{voice.GEMINI_BASE}/models/{model}:generateContent", params={"key": key},
                                  timeout=180, json={
                                      "contents": [{"parts": [{"text": f"{prompt}. {STYLE}"}]}],
                                      "generationConfig": {"responseModalities": ["IMAGE", "TEXT"],
                                                           "imageConfig": {"aspectRatio": "9:16"}}})
            except Exception as e:  # noqa: BLE001
                log.info("gemini image %s: %s", model, e)
                continue
            if r.status_code >= 400:
                log.info("gemini image %s: HTTP %s %s", model, r.status_code, r.text[:140])
                continue
            for p in (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", []):
                if "inlineData" in p:
                    out.write_bytes(base64.b64decode(p["inlineData"]["data"]))
                    return True
    return False


_PIPE = None


def _sd_turbo(prompt: str, out: Path, seed: int) -> bool:
    global _PIPE
    try:
        import torch
        from diffusers import AutoPipelineForText2Image
        if _PIPE is None:
            _PIPE = AutoPipelineForText2Image.from_pretrained("stabilityai/sd-turbo", torch_dtype=torch.float32)
            _PIPE.set_progress_bar_config(disable=True)
        img = _PIPE(prompt=f"{prompt}, {STYLE}", num_inference_steps=3, guidance_scale=0.0,
                    width=576, height=1024, generator=torch.Generator().manual_seed(seed)).images[0]
        img.resize((1080, 1920)).save(out)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("sd-turbo failed: %s", e)
        return False


def make_pictures() -> str:
    engine = "offline"
    colours = ["0x1b2a4a", "0x2a1b4a", "0x14324a", "0x3a2a1b"]
    for i, sc in enumerate(SCENES):
        out = WORK / f"key_{i:02d}.png"
        sc["image_path"] = str(out)
        if out.exists():
            continue
        if OFFLINE:
            ffmpeg("-f", "lavfi", "-i", f"color=c={colours[i % 4]}:s=1080x1920:d=1", "-frames:v", "1", str(out))
            continue
        if _gemini_image(sc["image"], out):
            engine = "gemini"
        elif _sd_turbo(sc["image"], out, seed=4242 + i):
            engine = "sd-turbo" if engine != "gemini" else "gemini + sd-turbo"
        log.info("picture %d: %s", i + 1, "ok" if out.exists() else "FAILED")
    made = sum(Path(sc["image_path"]).exists() for sc in SCENES)
    if made < len(SCENES) - 2:
        raise RuntimeError(f"only {made}/{len(SCENES)} pictures made")
    return engine


# ───────────── voices: one take per line, each character with its own voice ─────────────

USED: dict[str, str] = {}


def _line(i: int, sc: dict, cfg) -> Path:
    spk = SPEAKERS[sc["speaker"]]
    raw = WORK / f"line_{i:02d}.wav"
    if OFFLINE:
        secs = max(1.5, len(sc["narration"].split()) / 2.7)
        ffmpeg("-f", "lavfi", "-i", f"sine=frequency=220:duration={secs:.2f}", "-af", "volume=2", str(raw))
        USED[sc["speaker"]] = "tone"
        return raw
    text = f"{sc.get('delivery', '')} {sc['narration']}".strip()
    for key in (os.environ.get("GEMINI_API_KEY"), os.environ.get("GEMINI_API_KEY_2")):
        if not key:
            continue
        for attempt in range(2):
            try:
                model = voice._gemini_tts(text, spk["gemini"], spk["style"], key,
                                          list(cfg.voice.gemini_models), raw)
                USED[sc["speaker"]] = f"Gemini {spk['gemini']} ({model})"
                return raw
            except Exception as e:  # noqa: BLE001
                log.warning("line %d Gemini voice failed (%s)", i + 1, str(e)[:300])
                if "429" in str(e) and attempt == 0:
                    time.sleep(35)          # free-tier per-minute limit: wait and try once more
                    continue
                break
    name, rate, pitch = spk["edge"]
    mp3 = WORK / f"line_{i:02d}.mp3"
    import asyncio
    import edge_tts

    async def go():
        await edge_tts.Communicate(sc["narration"], name, rate=rate, pitch=pitch).save(str(mp3))
    asyncio.run(go())
    USED[sc["speaker"]] = USED.get(sc["speaker"]) or f"Edge {name}"
    return mp3


def multi_voice(scenes, cfg, provider, voice_name, workdir, eleven_key=None, gemini_key=None):
    """Same contract as voice.synthesize: (mastered voice+fx wav, scene durations, word timings)."""
    parts, durs, timings, t0 = [], [], [], 0.0
    gap = 0.18
    for i, sc in enumerate(scenes):
        raw = _line(i, sc, cfg)
        wav = WORK / f"line_{i:02d}_clean.wav"
        ffmpeg("-i", str(raw), "-af",
               "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
               "silenceremove=start_periods=1:start_threshold=-45dB,areverse,"
               f"apad=pad_dur={gap}", "-ar", str(voice.SR), "-ac", "1", str(wav))
        d = duration(str(wav))
        timings.append([(w, t0 + a, t0 + b) for w, a, b in voice._words_even(sc["narration"], max(0.4, d - gap))])
        parts.append(wav)
        durs.append(d)
        t0 += d
    (WORK / "vo_list.txt").write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    vo = WORK / "voice_only.wav"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(WORK / "vo_list.txt"), "-af", voice.VOICE_MASTER,
           "-ar", str(voice.SR), "-ac", "1", str(vo))
    track = WORK / "voice.wav"
    _mix_scene_sfx(vo, durs, scenes, track)
    return track, durs, timings


# ───────────── scene sound effects (all generated here, free) ─────────────

def _make_sfx(kind: str, secs: float, out: Path) -> Path:
    lav = {
        "hiss": f"anoisesrc=color=pink:amplitude=0.6:d={secs:.2f},highpass=f=2200,lowpass=f=7500,"
                f"afade=t=in:d=0.6,afade=t=out:st={max(0, secs - 0.6):.2f}:d=0.6",
        "heartbeat": (f"aevalsrc='sin(2*PI*55*t)*exp(-28*mod(t,0.8))+0.7*gte(mod(t,0.8),0.2)"
                      f"*sin(2*PI*48*t)*exp(-28*(mod(t,0.8)-0.2))':s=48000:d={secs:.2f},lowpass=f=160"),
        "spark": "anoisesrc=color=white:amplitude=0.9:d=0.35,highpass=f=2500,"
                 "volume='if(lt(mod(t,0.05),0.012),1,0.15)':eval=frame,afade=t=out:st=0.1:d=0.25",
        "ring": f"aevalsrc='0.6*sin(2*PI*425*t)*lt(mod(t,0.75),0.4)':s=48000:d={min(secs, 2.2):.2f}",
    }
    if kind in ("riser", "impact", "whoosh", "pop"):
        return sfx.get(kind)[0]
    ffmpeg("-f", "lavfi", "-i", lav[kind], "-ar", "48000", "-ac", "1", str(out))
    return out


def _mix_scene_sfx(vo: Path, durs: list[float], scenes: list[dict], out: Path) -> None:
    starts = [sum(durs[:i]) for i in range(len(durs))]
    inputs, chains = ["-i", str(vo)], []
    n = 1
    for i, sc in enumerate(scenes):
        for kind, offset, vol in sc.get("sfx", []):
            secs = max(0.5, durs[i] - offset + 0.3)
            path = _make_sfx(kind, secs, WORK / f"sfx_{i:02d}_{kind}.wav")
            inputs += ["-i", str(path)]
            ms = int((starts[i] + offset) * 1000)
            chains.append(f"[{n}:a]aresample=48000,aformat=channel_layouts=mono,volume={vol},adelay={ms}[f{n}]")
            n += 1
    if n == 1:
        ffmpeg("-i", str(vo), str(out))
        return
    mix = "[0:a]" + "".join(f"[f{k}]" for k in range(1, n))
    fc = ";".join(chains + [f"{mix}amix=inputs={n}:duration=first:normalize=0,alimiter=limit=0.95[a]"])
    ffmpeg(*inputs, "-filter_complex", fc, "-map", "[a]", "-ar", "48000", "-ac", "1", str(out))


# ───────────── Telegram (owner's private chat only) ─────────────

def send_for_approval(video: Path, caption: str) -> bool:
    tok = os.environ.get("YT_INBOX_BOT_TOKEN")
    try:
        owner = json.loads(Path("data/inbox/state-youtube.json").read_text()).get("owner")
    except Exception:  # noqa: BLE001
        owner = None
    if not tok or not owner:
        log.warning("Telegram: no bot token or owner chat — not sent")
        return False
    send = video
    if video.stat().st_size > 45_000_000:        # bots may upload up to 50 MB
        send = video.with_name("preview_tg.mp4")
        ffmpeg("-i", str(video), "-c:v", "libx264", "-crf", "26", "-preset", "medium", "-c:a", "aac",
               "-b:a", "128k", "-movflags", "+faststart", str(send))
    with open(send, "rb") as fh:
        r = requests.post(f"https://api.telegram.org/bot{tok}/sendVideo", timeout=300,
                          data={"chat_id": owner, "caption": caption[:1024], "supports_streaming": "true"},
                          files={"video": (send.name, fh, "video/mp4")})
    ok = r.ok and r.json().get("ok")
    log.info("Telegram sendVideo: %s %s", r.status_code, "" if ok else r.text[:200])
    return bool(ok)


def main() -> int:
    from run import Ctx, for_platform, load_config  # noqa: F401  (run.py's own config + logo)
    WORK.mkdir(parents=True, exist_ok=True)
    ctx = Ctx(dry_run=True, platform="hindi")
    cfg = ctx.cfg
    cfg["render"]["max_short_seconds"] = 58          # this test only: dialogue story runs ~45 s
    cfg["channel"]["end_cta"] = "Comment karo | Ghar walon ko bhejo ➜"
    engine = make_pictures()
    render.voice.synthesize = multi_voice            # this run only: one voice per character
    script = {"topic": "LPG gas leak at night: what to do", "visual_topic": "", "title": TITLE,
              "hook_text": "RAAT 11 BAJE: GAS KI SMELL", "share_text": "Ghar walon ko bhejo",
              "scenes": [{k: v for k, v in sc.items() if k not in ("sfx",)} | {"sfx": sc["sfx"]}
                         for sc in SCENES]}
    theme = cfg.visuals.themes[1]
    bed = music.pick_bed(cfg, [], "mysterious")
    video = OUT / "kya_karoge_test.mp4"
    meta = render.render_short(script, cfg, theme, "gemini", "Charon", WORK, video, bed,
                               None, None, os.environ.get("GEMINI_API_KEY"), ctx.logo(), strict=False)
    problems = qa.check(video, TITLE, DESCRIPTION, script, short_max=61.0)
    report = {"title": TITLE, "duration": meta["duration"], "pictures": engine, "voices": USED,
              "music": bed["path"].name if bed else None, "qa_problems": problems,
              "logo": bool(ctx.logo()), "description": DESCRIPTION}
    (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    for i in range(0, len(SCENES)):
        p = WORK / f"key_{i:02d}.png"
        if p.exists():
            ffmpeg("-i", str(p), "-vf", "scale=540:-2", str(OUT / f"key_{i:02d}.jpg"))
    log.info("REPORT %s", json.dumps(report, ensure_ascii=False))
    if problems:
        log.error("checker blocked it: %s", problems)
        return 1
    if not OFFLINE:
        voices = ", ".join(f"{k}: {v.split(' (')[0]}" for k, v in USED.items())
        cap = (f"🧪 TEST Short, not posted anywhere\n{TITLE}\n\n"
               f"Kya karoge? safety style, illustrated look, 3 voices ({voices}), our own sound effects. "
               f"{meta['duration']:.0f}s, checker passed.\n\n"
               "Tell Claude if you approve this style or what to change. Nothing changes until you say so.")
        report["telegram_sent"] = send_for_approval(video, cap)
        (OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
