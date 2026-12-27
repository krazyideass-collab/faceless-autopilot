"""Before/after bench for engine upgrades. Makes samples only; it has no way to post.

The same subject is written twice by the real writer: with the learnings switched off (exactly what
runs live today) and on. The new deep Short is then voiced and rendered.
Run by .github/workflows/upgrade-lab.yml on upgrade/* branches; results go to the branch upgrade-samples.
"""
from __future__ import annotations

import json
import logging
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run
from autopilot import dedupe, learnings, music, render, writer
from autopilot.media import duration, ffmpeg
from autopilot.voice import resolve_provider

log = logging.getLogger("lab")


def measure(script: dict) -> dict:
    sc = script["scenes"]
    words = [len(s["narration"].split()) for s in sc]
    total, pos = sum(words), 0
    out = {"title": script["title"], "words": total, "scenes": len(sc),
           "estimated_seconds": round(total / learnings.WPS), "opening": " ".join(s["narration"] for s in sc[:2]),
           "last_line": sc[-1]["narration"]}
    for s, w in zip(sc, words):
        if s.get("beat") and f"{s['beat']}_starts_pct" not in out:
            out[f"{s['beat']}_starts_pct"] = round(100 * pos / total)
        pos += w
    return out


def switch(ctx, on: bool) -> None:
    ctx.cfg["learnings"] = {**ctx.cfg["learnings"], "enabled": on}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = Path("lab-out")
    out.mkdir(exist_ok=True)
    data = Path(tempfile.mkdtemp()) / "data"
    shutil.copytree("data", data)                       # nothing the lab does reaches the real tracker
    report: dict = {}

    ctx = run.Ctx(dry_run=True, platform="hindi")
    ctx.cfg["paths"] = {**ctx.cfg["paths"], "data_dir": str(data)}
    ctx.tracker = run.Tracker(str(data))
    ctx.tracker.platform = "hindi"
    posted = dedupe.load_posted(ctx.tracker)
    deep, subject = None, "how a lift stays up when its rope breaks"
    try:
        deep = learnings.write_deep(ctx.cfg, ctx.llm(), posted, [p["topic"] for p in posted])
        subject = deep["topic"]
        report["hindi_after"] = measure(deep)
        (out / "hindi_after.json").write_text(json.dumps(deep, ensure_ascii=False, indent=1))
    except Exception as e:  # noqa: BLE001
        report["hindi_after_error"] = str(e)[:300]

    def save() -> None:
        (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    save()
    try:
        switch(ctx, False)
        fmt = next(f for f in ctx.cfg.formats if f["id"] == "hi_kaise")
        old = writer.write_script(ctx.cfg, ctx.llm(), fmt, [], [], extra=f"\n\nTHE SUBJECT IS FIXED: {subject}.")
        report["hindi_before"] = measure(old)
        (out / "hindi_before.json").write_text(json.dumps(old, ensure_ascii=False, indent=1))
    except Exception as e:  # noqa: BLE001
        report["hindi_before_error"] = str(e)[:300]
    save()

    en = run.Ctx(dry_run=True, platform="english")
    en.cfg["paths"] = dict(ctx.cfg["paths"])
    for name, on, fid in (("english_before", False, "how_it_works"), ("english_after", True, "hidden_reason")):
        try:
            switch(en, on)
            fmt = next(f for f in en.cfg.formats if f["id"] == fid)
            s = writer.write_script(en.cfg, en.llm(), fmt, [], [p["topic"] for p in posted], posted=posted)
            report[name] = measure(s)
            (out / f"{name}.json").write_text(json.dumps(s, ensure_ascii=False, indent=1))
        except Exception as e:  # noqa: BLE001
            report[name + "_error"] = str(e)[:300]
        save()

    if not deep or "render" not in Path("lab/request.txt").read_text().splitlines()[-1]:
        return                                          # words only: saves the free voice quota
    switch(ctx, True)
    c = learnings.deep_config(ctx.cfg)
    provider = resolve_provider(c, None, ctx.keys["GEMINI_API_KEY"])
    voice = (c.voice.gemini_voices if provider == "gemini" else c.voice.voices)[0]
    full = out / "full.mp4"
    meta = render.render_short(deep, c, c.visuals.themes[1], provider, voice, out / "_work", full,
                               music.pick_bed(c, [], deep.get("music_mood", "")), ctx.stock(),
                               None, ctx.keys["GEMINI_API_KEY"], None, strict=False)
    report["render"] = {"seconds": meta["duration"], "stock_shots": len(meta["stock"]),
                        "scenes": len(deep["scenes"]), "voice": provider}
    from autopilot import qa
    report["checker"] = qa.check(full, deep["title"], deep["description"], deep, short_max=179.0)
    save()
    ffmpeg("-i", str(full), "-vf", "scale=720:-2", "-c:v", "libx264", "-preset", "medium", "-crf", "25",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out / "hindi_after.mp4"))
    log.info("sample %.1fs", duration(str(full)))
    full.unlink()
    shutil.rmtree(out / "_work", ignore_errors=True)


if __name__ == "__main__":
    main()
