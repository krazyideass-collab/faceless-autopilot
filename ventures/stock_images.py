"""AI stock images for Adobe Stock (global buyers, paid in USD).  OFF by default: image
generation through the Gemini API is usually billed (roughly a few US cents per image).

Each run:
  1. AI picks in-demand, under-supplied commercial themes (India-specific business, festivals,
     lifestyle, copy-space backgrounds) and writes prompts, titles and 25-45 keywords
  2. generates the images, upscales them to ≥4 MP (Adobe's minimum)
  3. uploads them to your Adobe Stock contributor SFTP and sends you the metadata CSV on Telegram
Your part (about 2 minutes per batch): Adobe Stock contributor portal → Upload CSV → tick
"Created using generative AI tools" → Submit. Adobe requires that AI disclosure.

Secrets: GEMINI_API_KEY (billing enabled), ADOBE_SFTP_USER, ADOBE_SFTP_PASSWORD,
         TG_BOT_TOKEN + TG_OWNER_CHAT_ID
"""
from __future__ import annotations

import base64
import csv
import io
import logging

from PIL import Image, ImageFilter

from .core import ROOT, State, ask_json, env, http, missing, notify, now_ist

log = logging.getLogger("ventures.stock")
NAME = "stock_images"
CATEGORIES = ("1 Animals, 2 Buildings and Architecture, 3 Business, 4 Drinks, 5 The Environment, "
              "6 States of Mind, 7 Food, 8 Graphic Resources, 9 Hobbies and Leisure, 10 Industry, "
              "11 Landscapes, 12 Lifestyle, 13 People, 14 Plants and Flowers, 15 Culture and Religion, "
              "16 Science, 17 Social Issues, 18 Sports, 19 Technology, 20 Transport, 21 Travel")

SYSTEM = ("You are an Adobe Stock top seller who knows what buyers search for and what is under-supplied. "
          "No real people, celebrities, brands, logos, trademarks, artworks or recognizable buildings. "
          "Return only JSON.")


def plan(c: dict, recent: list[str], n: int) -> list[dict]:
    return ask_json(SYSTEM, f"""Themes to draw from: {c['themes']}
Upcoming season/holidays to target (buyers shop 1-3 months ahead): {c.get('season_hint', 'infer from today')}
Today: {now_ist():%d %B %Y}
Recent titles (avoid): {recent[:60]}
Create {n} image briefs. JSON list of:
{{"prompt": "detailed photorealistic prompt, natural light, commercial composition, copy space where useful",
  "title": "max 70 chars, plain descriptive English (no keyword stuffing)",
  "keywords": ["25-45 single or two-word keywords, most important first"],
  "category": <number from: {CATEGORIES}>,
  "aspect": "3:2" or "2:3" or "16:9" or "1:1"}}""", max_tokens=6000, temperature=0.9)


def generate(prompt: str, aspect: str, models: list[str]) -> Image.Image:
    key = env("GEMINI_API_KEY")
    last = ""
    for m in models:
        r = http("POST", f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent",
                 params={"key": key}, timeout=180,
                 json={"contents": [{"parts": [{"text": prompt}]}],
                       "generationConfig": {"responseModalities": ["IMAGE"],
                                            "imageConfig": {"aspectRatio": aspect}}})
        if r.status_code >= 400:
            last = f"{m}: {r.status_code} {r.text[:200]}"
            continue
        for cand in r.json().get("candidates", []):
            for part in cand.get("content", {}).get("parts", []):
                data = (part.get("inlineData") or part.get("inline_data") or {}).get("data")
                if data:
                    return Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB")
        last = f"{m}: no image in response"
    raise RuntimeError(f"image generation failed: {last}")


def upscale(img: Image.Image, min_px: int = 4_300_000) -> Image.Image:
    w, h = img.size
    if w * h >= min_px:
        return img
    s = (min_px / (w * h)) ** 0.5
    big = img.resize((int(w * s) + 1, int(h * s) + 1), Image.LANCZOS)
    return big.filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2))


def sftp_upload(files: list) -> None:
    import paramiko
    t = paramiko.Transport(("sftp.contributor.adobestock.com", 22))
    try:
        t.connect(username=env("ADOBE_SFTP_USER"), password=env("ADOBE_SFTP_PASSWORD"))
        sftp = paramiko.SFTPClient.from_transport(t)
        for f in files:
            sftp.put(str(f), f.name)
        sftp.close()
    finally:
        t.close()


def run(cfg: dict, dry: bool = False) -> int:
    c = cfg.get("stock_images", {})
    if not c.get("enabled", False):
        return 0
    need = missing("GEMINI_API_KEY") + ([] if dry else missing("ADOBE_SFTP_USER", "ADOBE_SFTP_PASSWORD"))
    if need:
        log.info("stock: skipped, missing %s", need)
        return 0
    st = State(NAME)
    batch = now_ist().strftime("%Y%m%d")
    if st.seen(f"batch:{batch}") and not dry:
        return 0
    n = int(c.get("images_per_batch", 8))
    briefs = plan(c, st.get("recent", []), n)
    out = ROOT / "output" / "stock" / batch
    out.mkdir(parents=True, exist_ok=True)
    rows, files = [], []
    for i, b in enumerate(briefs[:n]):
        try:
            img = upscale(generate(b["prompt"], b.get("aspect", "3:2"), c.get("models", ["gemini-2.5-flash-image"])))
        except Exception as e:  # noqa: BLE001
            log.warning("image %d failed: %s", i, e)
            continue
        f = out / f"{batch}_{i:02d}.jpg"
        img.save(f, "JPEG", quality=95)
        files.append(f)
        kws = [k.strip().lower() for k in b["keywords"] if k.strip()][:49]
        rows.append([f.name, b["title"][:200], ", ".join(kws), b.get("category", 12), ""])
    if not files:
        raise RuntimeError("no stock images were generated")
    meta = out / f"adobe_stock_{batch}.csv"
    with open(meta, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["Filename", "Title", "Keywords", "Category", "Releases"])
        w.writerows(rows)
    if dry:
        log.info("[dry] %d stock images + %s", len(files), meta)
        return len(files)
    sftp_upload(files)
    notify(f"🖼 {len(files)} AI stock images uploaded to Adobe Stock.\nAdobe Stock contributor portal → "
           "Upload CSV (this file) → select all → tick 'Created using generative AI tools' → Submit.",
           document=meta)
    st.mark(f"batch:{batch}")
    for r in rows:
        st.d["recent"] = ([r[1]] + st.d["recent"])[:120]
    st.save()
    return len(files)
