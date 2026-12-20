"""Pictures of Maa for each reel: several images that change through the reel.

Order of sources (free only):
1. The owner's own photos — sent to @BhaktiReelsInbox_bot with "meldi photo" / "chamunda photo"
   in the caption — kept in data/bhakti/photos/<deity>/.
2. Fresh AI paintings made today: Gemini image (if quota) → Pollinations FLUX (free, no key).
3. The growing library of earlier AI paintings (data/bhakti/library/<deity>/) as a fallback.
Every fresh painting is added to the library (newest 40 kept per Maa).
"""
from __future__ import annotations

import base64
import logging
import random
import time
from pathlib import Path
from urllib.parse import quote

import requests

from . import core

log = logging.getLogger("bhakti.images")

SCENES = {
    "meldi": [
        "seated on a white goat in a glowing village temple at sunrise",
        "close portrait, serene compassionate eyes, golden crown and red chundadi, soft divine light",
        "blessing devotees with raised right hand, marigold garlands, hundreds of diyas around",
        "in a festive Navratri garba night setting with colourful lights behind",
        "standing tall with golden trishul, red chundadi flowing, temple bells and flowers",
        "riding a white goat across golden fields of Gujarat at dusk, divine aura",
    ],
    "chamunda": [
        "on the Chotila hilltop temple at sunrise, red flag fluttering, golden sky",
        "close portrait, powerful loving eyes, golden crown and red saree, divine glow",
        "seated on a majestic lion, holding trishul, devotees climbing hill steps below",
        "blessing with raised hand, surrounded by diyas and marigolds, temple interior",
        "during Navratri aarti, lamps and incense smoke, rich red and gold",
        "standing victorious, radiant golden aura, sacred hill and temple behind at dusk",
    ],
}
STYLE = ("original devotional Indian painting, highly detailed, rich red saffron and gold, "
         "reverent, beautiful, cinematic lighting, vertical composition, no text, no watermark, no logo")


def _ok_image(b: bytes) -> bool:
    return len(b) > 30_000 and (b[:3] == b"\xff\xd8\xff" or b[:8] == b"\x89PNG\r\n\x1a\n" or b[8:12] == b"WEBP")


def _gemini(cfg, prompt: str) -> bytes | None:
    key = core.env("GEMINI_API_KEY")
    if not key or not cfg.art.get("gemini_images", True):
        return None
    for model in cfg.art.image_models:
        try:
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              params={"key": key}, timeout=180,
                              json={"contents": [{"parts": [{"text": prompt}]}],
                                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"],
                                                         "imageConfig": {"aspectRatio": "4:5"}}})
            if r.status_code == 429:
                return None                      # no image quota today: don't try the next model
            if r.status_code >= 400:
                continue
            for p in r.json()["candidates"][0]["content"]["parts"]:
                if "inlineData" in p:
                    return base64.b64decode(p["inlineData"]["data"])
        except Exception as e:  # noqa: BLE001
            log.info("images: gemini %s: %s", model, e)
    return None


def _pollinations(prompt: str, seed: int) -> bytes | None:
    url = f"https://image.pollinations.ai/prompt/{quote(prompt)}"
    for attempt in range(3):
        try:
            r = requests.get(url, timeout=150, params={"width": 864, "height": 1080, "model": "flux",
                                                       "seed": seed + attempt, "nologo": "true", "enhance": "true"})
            if r.status_code < 400 and _ok_image(r.content):
                return r.content
            log.info("images: pollinations %s (%d bytes)", r.status_code, len(r.content))
        except Exception as e:  # noqa: BLE001
            log.info("images: pollinations: %s", e)
        time.sleep(8 * (attempt + 1))
    return None


def _ext(b: bytes) -> str:
    return ".png" if b[:4] == b"\x89PNG" else ".webp" if b[8:12] == b"WEBP" else ".jpg"


def library(cfg, deity: str) -> Path:
    p = core.data(cfg, f"library/{deity}")
    p.mkdir(parents=True, exist_ok=True)
    return p


def photos(cfg, deity: str) -> list[Path]:
    p = core.data(cfg, f"photos/{deity}")
    return sorted(x for x in p.glob("*") if x.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")) if p.exists() else []


def for_reel(cfg, script: dict, work: Path, n: int = 4, seed: int = 1) -> list[Path]:
    deity = script["deity"]
    d = cfg.deities[deity]
    rnd = random.Random(seed)
    picked: list[Path] = []
    own = photos(cfg, deity)
    if own:
        picked += rnd.sample(own, min(len(own), max(1, n // 2)))
    scenes = rnd.sample(SCENES[deity], len(SCENES[deity]))
    note = script.get("image_note", "")
    lib = library(cfg, deity)
    fresh = 0
    for i, scene in enumerate(scenes):
        if len(picked) >= n:
            break
        prompt = (f"{d['name_en']}, the Gujarati Hindu mother goddess, {scene}"
                  + (f", {note}" if note and i == 0 else "") + f", {STYLE}")
        img = _gemini(cfg, prompt) or _pollinations(prompt, seed * 10 + i)
        if not img:
            continue
        f = lib / f"{core.now(cfg).strftime('%Y%m%d')}-{seed}-{i}{_ext(img)}"
        f.write_bytes(img)
        picked.append(f)
        fresh += 1
    if len(picked) < n:                          # fill from earlier paintings
        old = [x for x in sorted(lib.glob("*")) if x not in picked]
        picked += rnd.sample(old, min(len(old), n - len(picked)))
    files = sorted(lib.glob("*"))
    for x in files[:-40]:                        # keep the newest 40
        x.unlink()
    log.info("images %s: %d pictures (%d own, %d fresh AI)", deity, len(picked),
             len([p for p in picked if p in own]), fresh)
    rnd.shuffle(picked)
    return picked
