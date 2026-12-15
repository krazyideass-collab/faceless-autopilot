"""Channel logo watermark.

Source priority:
  1. assets/brand/logo.png (or .jpg) — drop your own logo file here to override
  2. your YouTube channel's profile picture, fetched automatically via the API and cached in data/
The logo is turned into a clean circular badge with a thin white ring.
"""
from __future__ import annotations

import logging
from pathlib import Path

import requests

from .config import ROOT

log = logging.getLogger(__name__)


def _circle_badge(src: Path, out: Path, size: int = 512) -> Path:
    from PIL import Image, ImageDraw, ImageOps

    img = Image.open(src).convert("RGBA")
    img = ImageOps.fit(img, (size, size), Image.LANCZOS)
    scale = 4  # supersampled mask for smooth edges
    mask = Image.new("L", (size * scale, size * scale), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * scale - 1, size * scale - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    badge = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    badge.paste(img, (0, 0), mask)
    ring = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
    w = int(size * scale * 0.035)
    ImageDraw.Draw(ring).ellipse((w // 2, w // 2, size * scale - w // 2, size * scale - w // 2),
                                 outline=(255, 255, 255, 235), width=w)
    badge = Image.alpha_composite(badge, ring.resize((size, size), Image.LANCZOS))
    badge.save(out)
    return out


def fetch_channel_logo(token: str, out: Path) -> Path | None:
    r = requests.get("https://www.googleapis.com/youtube/v3/channels",
                     params={"part": "snippet", "mine": "true"},
                     headers={"Authorization": f"Bearer {token}"}, timeout=30)
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        return None
    th = items[0]["snippet"].get("thumbnails", {})
    url = (th.get("high") or th.get("medium") or th.get("default") or {}).get("url")
    if not url:
        return None
    url = url.replace("=s88-", "=s800-").replace("=s240-", "=s800-")
    img = requests.get(url, timeout=60)
    img.raise_for_status()
    out.write_bytes(img.content)
    log.info("brand: fetched logo for channel %s", items[0]["snippet"].get("title"))
    return out


def get_logo(data_dir: str, yt_token_fn=None) -> Path | None:
    data = Path(data_dir)
    badge = data / "logo_badge.png"
    custom = next((p for p in (ROOT / "assets" / "brand").glob("logo.*")
                   if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")), None)
    try:
        if custom:
            if not badge.exists() or badge.stat().st_mtime < custom.stat().st_mtime:
                _circle_badge(custom, badge)
            return badge
        if badge.exists():
            return badge
        if yt_token_fn:
            token = yt_token_fn()
            if token:
                src = fetch_channel_logo(token, data / "logo_source.jpg")
                if src:
                    return _circle_badge(src, badge)
    except Exception as e:  # noqa: BLE001
        log.warning("brand: no watermark (%s)", e)
    return None
