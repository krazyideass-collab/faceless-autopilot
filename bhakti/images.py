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
        "full figure, seated gracefully on her white goat, eight arms holding trishul, sword, damru, lotus, "
        "conch and blessing hand, inside an ornate golden village temple shrine",
        "close-up divine portrait, serene compassionate Indian face, big kind eyes, kumkum tilak, nose ring, "
        "heavy gold temple jewellery and crown, red bandhani chundadi with gold zari border",
        "standing on a lotus with her white goat beside her, eight arms, raised blessing hand, golden halo, "
        "devotees offering coconut and red chundadi below, hundreds of diyas",
        "seated on a golden throne in a Gujarati village temple at dawn, marigold garlands, brass bells, "
        "incense smoke, white goat at her feet, eight arms with weapons",
        "Navratri night, glowing garba lamps and colourful torans behind her, eight arms, white goat, "
        "radiant golden aura, joyful divine smile",
        "riding her white goat across golden fields of Saurashtra at sunset, eight arms, red chundadi "
        "flowing, divine light rays, village temple flag in the distance",
    ],
    "chamunda": [
        "full figure seated on a majestic lion, eight arms holding trishul, sword, khappar and lotus, "
        "the Chotila hilltop temple glowing behind her at sunrise",
        "close-up divine portrait, powerful yet loving Indian face, fierce kind eyes, kumkum tilak, "
        "heavy gold crown and jewellery, deep red silk saree with gold zari",
        "standing victorious with trishul raised, lion beside her, radiant golden aura, sacred hill with "
        "hundreds of lit steps behind",
        "inside the Chotila temple sanctum, silver chhatra above, red chundadi, garlands of red hibiscus, "
        "aarti flames and brass lamps",
        "Navratri aarti night, glowing lamps and incense smoke, eight arms, lion at her feet, rich red and gold",
        "seated on a lion atop the Chotila hill at golden hour, red temple flag fluttering, devotees climbing steps",
    ],
}
STYLE = ("traditional Indian devotional calendar art, classic Raja Ravi Varma style oil painting, "
         "masterpiece, ultra detailed, sharp focus, correct anatomy, symmetrical face, rich saffron red "
         "and gold palette, warm divine lighting, reverent, vertical portrait composition, "
         "no text, no letters, no watermark, no logo, no frame")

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


_last_call = [0.0]


def _pollinations(prompt: str, seed: int) -> bytes | None:
    """Free FLUX images. Anonymous use allows about one image every ~15 s, so calls are spaced."""
    url = f"https://image.pollinations.ai/prompt/{quote(prompt)}"
    for attempt in range(3):
        wait = 18 - (time.time() - _last_call[0])
        if wait > 0:
            time.sleep(wait)
        _last_call[0] = time.time()
        try:
            r = requests.get(url, timeout=180, params={"width": 1080, "height": 1350, "model": "flux",
                                                       "seed": seed + attempt, "nologo": "true",
                                                       "private": "true", "referrer": "bhakti-reels"})
            if r.status_code < 400 and _ok_image(r.content):
                return r.content
            log.info("images: pollinations %s (%d bytes)", r.status_code, len(r.content))
        except Exception as e:  # noqa: BLE001
            log.info("images: pollinations: %s", e)
        time.sleep(15 * (attempt + 1))
    return None


def _polish(b: bytes) -> bytes:
    """Sharpen + gentle contrast/colour lift so the paintings look crisp on a phone."""
    try:
        import io
        from PIL import Image, ImageEnhance, ImageFilter
        im = Image.open(io.BytesIO(b)).convert("RGB")
        if im.width < 1080:
            im = im.resize((1080, int(im.height * 1080 / im.width)), Image.LANCZOS)
        im = im.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
        im = ImageEnhance.Contrast(im).enhance(1.06)
        im = ImageEnhance.Color(im).enhance(1.08)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=93)
        return out.getvalue()
    except Exception:  # noqa: BLE001
        return b


FREE_LICENSES = ("cc0", "public domain", "pd", "cc by", "cc-by", "cc by-sa", "cc-by-sa")
UA = {"User-Agent": "BhaktiReelsBot/1.0 (devotional Instagram page; contact via GitHub krazyideass-collab)"}


def _credits(cfg) -> dict:
    return core.read_json(core.data(cfg, "commons/credits.json"), {})


def commons(cfg, deity: str, want: int, rnd: random.Random) -> list[Path]:
    """Real photos of Maa / her temples from Wikimedia Commons with free licences only
    (CC0, public domain, CC BY, CC BY-SA). Credits are kept for the caption."""
    folder = core.data(cfg, f"commons/{deity}")
    folder.mkdir(parents=True, exist_ok=True)
    credits = _credits(cfg)
    have = [p for p in folder.glob("*") if p.name in credits]
    if len(have) < want * 2:                       # top up the local stock (searched at most once a day)
        stamp = core.data(cfg, f"commons/{deity}.searched")
        today = core.now(cfg).strftime("%Y-%m-%d")
        if not stamp.exists() or stamp.read_text() != today:
            stamp.write_text(today)
            for q in cfg.deities[deity].get("commons_queries", []):
                try:
                    r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
                        "action": "query", "format": "json", "generator": "search", "gsrsearch": q,
                        "gsrnamespace": 6, "gsrlimit": 30, "prop": "imageinfo",
                        "iiprop": "url|mime|size|extmetadata", "iiurlwidth": 1080})
                    pages = (r.json().get("query") or {}).get("pages", {}).values()
                    log.info("images: commons '%s': HTTP %s, %d results", q, r.status_code, len(pages))
                except Exception as e:  # noqa: BLE001
                    log.info("images: commons '%s': %s", q, e)
                    continue
                for pg in pages:
                    ii = (pg.get("imageinfo") or [{}])[0]
                    md = ii.get("extmetadata") or {}
                    lic = (md.get("LicenseShortName", {}).get("value") or "").lower()
                    if ii.get("mime") not in ("image/jpeg", "image/png") or ii.get("width", 0) < 600:
                        continue
                    if not any(lic.startswith(x) for x in FREE_LICENSES) or "nc" in lic or "nd" in lic:
                        continue
                    if any(b in (pg.get("title", "")).lower() for b in BAD_WORDS):
                        continue
                    name = f"c{pg.get('pageid')}.jpg"
                    if name in credits:
                        continue
                    try:
                        img = requests.get(ii.get("thumburl") or ii["url"], headers=UA, timeout=60).content
                    except Exception:  # noqa: BLE001
                        continue
                    if not _ok_image(img):
                        log.info("images: commons skip %s (download %d bytes)", name, len(img))
                        continue
                    (folder / name).write_bytes(img)
                    import re as _re
                    artist = _re.sub(r"<[^>]+>", "", md.get("Artist", {}).get("value") or "unknown").strip()[:60]
                    credits[name] = {"artist": artist, "license": md.get("LicenseShortName", {}).get("value", ""),
                                     "title": pg.get("title", ""), "page": ii.get("descriptionurl", ""), "deity": deity}
            core.write_json(core.data(cfg, "commons/credits.json"), credits)
            have = [p for p in folder.glob("*") if p.name in credits]
    log.info("images: commons %s: %d usable in stock", deity, len(have))
    return rnd.sample(have, min(len(have), want))


BAD_WORDS = ("nude", "naked", "erotic", "bare", "breast", "topless", "sexy", "bikini", "kiss", "tantra", "blood",
             "sacrifice", "bali", "skull", "corpse", "cremation")


def openverse(cfg, deity: str, want: int, rnd: random.Random) -> list[Path]:
    """Creative Commons images that allow commercial use, via Openverse (free, no key) — the automatic
    equivalent of Google Images → Tools → Usage rights → Creative Commons. Credits kept for captions."""
    folder = core.data(cfg, f"commons/{deity}")
    folder.mkdir(parents=True, exist_ok=True)
    credits = _credits(cfg)
    stamp = core.data(cfg, f"commons/{deity}.openverse")
    today = core.now(cfg).strftime("%Y-%m-%d")
    if not stamp.exists() or stamp.read_text() != today:
        stamp.write_text(today)
        for q in cfg.deities[deity].get("openverse_queries", []):
            try:
                r = requests.get("https://api.openverse.org/v1/images/", headers=UA, timeout=30, params={
                    "q": q, "license_type": "commercial", "page_size": 20, "mature": "false"})
                results = r.json().get("results", []) if r.status_code < 400 else []
                log.info("images: openverse '%s': HTTP %s, %d results", q, r.status_code, len(results))
            except Exception as e:  # noqa: BLE001
                log.info("images: openverse '%s': %s", q, e)
                continue
            for it in results:
                text = f"{it.get('title', '')} {' '.join(t.get('name', '') for t in it.get('tags') or [])}".lower()
                lic = (it.get("license") or "").lower()
                if any(b in text for b in BAD_WORDS) or "nc" in lic or "nd" in lic:
                    continue
                if (it.get("width") or 0) and it["width"] < 600:
                    continue
                name = f"o{it['id'][:12]}.jpg"
                if name in credits:
                    continue
                try:
                    img = requests.get(it["url"], headers=UA, timeout=60).content
                except Exception:  # noqa: BLE001
                    continue
                if not _ok_image(img):
                    log.info("images: openverse skip %s (download %d bytes)", name, len(img))
                    continue
                (folder / name).write_bytes(_polish(img))
                credits[name] = {"artist": (it.get("creator") or "unknown")[:60],
                                 "license": f"CC {it.get('license', '').upper()} {it.get('license_version', '')}".strip(),
                                 "title": it.get("title", ""), "page": it.get("foreign_landing_url", ""),
                                 "deity": deity, "source": it.get("source", "")}
        core.write_json(core.data(cfg, "commons/credits.json"), credits)
    have = [p for p in folder.glob("o*") if p.name in credits]
    log.info("images: openverse %s: %d usable in stock", deity, len(have))
    return rnd.sample(have, min(len(have), want))


def credit_line(cfg, paths: list[Path]) -> str:
    c = _credits(cfg)
    used = [c[p.name] for p in paths if p.name in c]
    if not used:
        return ""
    return "📷 Photos: " + "; ".join(
        f"{u['artist']} / {u.get('source') or 'Wikimedia Commons'} ({u['license']})" for u in used)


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
    # ~30% of reels are symbol-only, but never both Maa on the same day: one shared roll per day,
    # Meldi takes the low end, Chamunda the high end.
    share = float(cfg.art.get("symbol_only_share", 0.3))
    roll = random.Random("sym-" + core.now(cfg).strftime("%Y-%m-%d")).random()
    symbols_only = (roll < share if deity == "meldi" else roll > 1 - share) and not own
    if symbols_only:
        log.info("images %s: symbol-only reel this time (by design, ~30%%)", deity)
    if cfg.art.get("real_photos", True) and len(picked) < n and not symbols_only:
        for fn in (commons, openverse):           # museum / temple art + Creative Commons images
            if len(picked) >= n:
                break
            try:
                picked += [p for p in fn(cfg, deity, n - len(picked), rnd) if p not in picked]
            except Exception as e:  # noqa: BLE001
                log.info("images: %s failed: %s", fn.__name__, e)
    if len(picked) < 2 and not own:
        picked = []                               # too few real images: use the drawn symbolic art
    if not cfg.art.get("ai_images", False):
        # No AI images of Maa: only the owner's photos and freely licensed real temple photos.
        # With none, the reel uses the drawn symbolic art (trishul / Chotila shrine, diyas, mandala).
        rnd.shuffle(picked)
        log.info("images %s: %d pictures (AI images off)", deity, len(picked))
        return picked
    scenes = rnd.sample(SCENES[deity], len(SCENES[deity]))
    note = script.get("image_note", "")
    lib = library(cfg, deity)
    fresh = 0
    for i, scene in enumerate(scenes):
        if len(picked) >= n:
            break
        prompt = (f"{d['name_en']}, the Gujarati Hindu mother goddess (Mataji), {scene}"
                  + (f", {note}" if note and i == 0 else "") + f", {STYLE}")
        img = _gemini(cfg, prompt) or _pollinations(prompt, seed * 10 + i)
        if not img:
            continue
        img = _polish(img)
        f = lib / f"{core.now(cfg).strftime('%Y%m%d')}-{seed}-{i}.jpg"
        f.write_bytes(img)
        picked.append(f)
        fresh += 1
    if len(picked) < n:                          # fill from earlier paintings
        old = [x for x in sorted(lib.glob("*")) if x not in picked]
        picked += rnd.sample(old, min(len(old), n - len(picked)))
    files = sorted(lib.glob("*"))
    for x in files[:-40]:                        # keep the newest 40
        x.unlink()
    log.info("images %s: %d pictures (%d own, %d Commons photos, %d fresh AI)", deity, len(picked),
             len([p for p in picked if p in own]), len([p for p in picked if p.name in _credits(cfg)]), fresh)
    rnd.shuffle(picked)
    return picked
