"""Pinterest affiliate pins on autopilot (US / UK / global audience, earns in USD).

Each run posts ONE pin:
  1. picks the board whose turn it is (boards are created automatically on first run)
  2. AI writes a fresh idea for that niche: title, SEO description, overlay text,
     a photo search and an Amazon search phrase (never repeats recent ideas)
  3. builds a 1000×1500 pin: free Pixabay photo (commercial use OK) + bold text overlay
  4. links it to an Amazon search with YOUR associate tag (no website needed) and posts it

Secrets: PINTEREST_APP_ID, PINTEREST_APP_SECRET, PINTEREST_REFRESH_TOKEN, AMAZON_US_TAG,
         PIXABAY_API_KEY, GEMINI_API_KEY (or ANTHROPIC_API_KEY); optional GH_PAT so rotated
         Pinterest tokens are saved back automatically.
"""
from __future__ import annotations

import base64
import io
import logging
import random
import textwrap
from urllib.parse import quote_plus

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .core import (ROOT, State, ask_json, env, http, missing, notify,
                   update_github_secret)

log = logging.getLogger("ventures.pinterest")
NAME = "pinterest"
API = "https://api.pinterest.com/v5"
W, H = 1000, 1500
FONT_B = ROOT / "assets/fonts/Poppins-Bold.ttf"
FONT_M = ROOT / "assets/fonts/Poppins-Medium.ttf"


# ── auth ──────────────────────────────────────────────────────────────────────
def _basic() -> str:
    return base64.b64encode(f"{env('PINTEREST_APP_ID')}:{env('PINTEREST_APP_SECRET')}".encode()).decode()


def access_token() -> str:
    r = http("POST", f"{API}/oauth/token",
             headers={"Authorization": f"Basic {_basic()}",
                      "Content-Type": "application/x-www-form-urlencoded"},
             data={"grant_type": "refresh_token", "refresh_token": env("PINTEREST_REFRESH_TOKEN")})
    if r.status_code >= 400:
        raise RuntimeError(f"Pinterest token refresh failed {r.status_code}: {r.text[:300]}")
    body = r.json()
    new_rt = body.get("refresh_token")
    if new_rt and new_rt != env("PINTEREST_REFRESH_TOKEN"):
        if not update_github_secret("PINTEREST_REFRESH_TOKEN", new_rt):
            notify("⚠️ Pinterest issued a new refresh token but GH_PAT isn't set, so it couldn't be "
                   "saved. Add GH_PAT (see SETUP-VENTURES.md) or posting will stop when the old one expires.")
    return body["access_token"]


def api(tok: str, method: str, path: str, **kw):
    r = http(method, f"{API}{path}", headers={"Authorization": f"Bearer {tok}"}, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"Pinterest {method} {path} → {r.status_code}: {r.text[:400]}")
    return r.json() if r.text else {}


def ensure_boards(tok: str, boards_cfg: list[dict], st: State) -> dict:
    ids = st.get("boards", {})
    if all(b["name"] in ids for b in boards_cfg):
        return ids
    existing, bookmark = {}, None
    while True:
        res = api(tok, "GET", "/boards", params={"page_size": 100, **({"bookmark": bookmark} if bookmark else {})})
        existing.update({b["name"]: b["id"] for b in res.get("items", [])})
        bookmark = res.get("bookmark")
        if not bookmark:
            break
    for b in boards_cfg:
        if b["name"] in existing:
            ids[b["name"]] = existing[b["name"]]
        elif b["name"] not in ids:
            made = api(tok, "POST", "/boards", json={"name": b["name"], "description": b.get("description", ""),
                                                      "privacy": "PUBLIC"})
            ids[b["name"]] = made["id"]
            log.info("created board %s", b["name"])
    st.set("boards", ids)
    return ids


# ── idea + image ──────────────────────────────────────────────────────────────
SYSTEM = ("You are a top Pinterest marketer for a US audience. You write save-worthy, keyword-rich pins "
          "that lead to Amazon shopping searches. Honest, no fake claims, no invented prices or brands' "
          "trademarks in overlay text. Return only JSON.")


def pin_idea(board: dict, recent: list[str], cfg: dict) -> dict:
    return ask_json(SYSTEM, f"""Board: {board['name']} — {board.get('description', '')}
Season/date context: {cfg.get('season_hint', 'use the current season and upcoming US holidays')}
Recent pins (do NOT repeat or closely resemble): {recent[:40]}

Create ONE new pin. JSON:
{{"title": "max 90 chars, searchable phrase people type on Pinterest",
  "description": "300-450 chars, natural sentences packed with 4-6 search keywords, ends with 'Affiliate link: I may earn a commission.'",
  "overlay": "3-7 word headline printed on the image, Title Case",
  "kicker": "2-4 word small line above the headline, e.g. 'UNDER $30' or 'SMALL SPACE FIX' (only if true for an Amazon search)",
  "photo_query": "2-4 word Pixabay photo search that shows the vibe (no brand names)",
  "amazon_search": "3-6 word Amazon search phrase that lists products matching the pin",
  "alt_text": "max 400 chars describing the image"}}""", max_tokens=1200, temperature=0.95)


def pixabay_photo(query: str) -> Image.Image | None:
    key = env("PIXABAY_API_KEY")
    if not key:
        return None
    for q in (query, " ".join(query.split()[:2])):
        try:
            res = http("GET", "https://pixabay.com/api/", params={
                "key": key, "q": q[:100], "image_type": "photo", "orientation": "vertical",
                "safesearch": "true", "per_page": 30, "min_height": 1500}).json()
            hits = res.get("hits", [])
            if not hits:
                continue
            pick = random.choice(hits[:12])
            raw = http("GET", pick.get("largeImageURL") or pick["webformatURL"]).content
            return Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception as e:  # noqa: BLE001
            log.warning("pixabay %r failed: %s", q, e)
    return None


def _wrap(draw, text, font, max_w):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if draw.textlength(t, font=font) <= max_w:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + [cur] if cur else lines


def render_pin(photo: Image.Image | None, overlay: str, kicker: str, brand: str, accent: str) -> bytes:
    if photo is not None:
        img = ImageOps.fit(photo, (W, H), Image.LANCZOS, centering=(0.5, 0.4))
    else:
        top, bot = (random.randint(40, 90) for _ in range(2))
        img = Image.new("RGB", (W, H), (top, 40, bot))
    # readable bottom panel: blurred, darkened band with a soft gradient edge
    band_h = 640
    band = img.crop((0, H - band_h, W, H)).filter(ImageFilter.GaussianBlur(18))
    shade = Image.new("RGB", band.size, (12, 12, 18))
    band = Image.blend(band, shade, 0.62)
    mask = Image.linear_gradient("L").resize((W, band_h))
    mask = mask.point(lambda v: min(255, int(v * 2.2)))
    img.paste(band, (0, H - band_h), mask)

    d = ImageDraw.Draw(img)
    size = 92
    while size > 56:
        f = ImageFont.truetype(str(FONT_B), size)
        lines = _wrap(d, overlay, f, W - 140)
        if len(lines) <= 3:
            break
        size -= 6
    lh = int(size * 1.15)
    y = H - 110 - lh * len(lines)
    if kicker:
        fk = ImageFont.truetype(str(FONT_B), 34)
        tw = d.textlength(kicker.upper(), font=fk)
        d.rounded_rectangle((70, y - 78, 70 + tw + 40, y - 22), radius=28, fill=accent)
        d.text((90, y - 74), kicker.upper(), font=fk, fill=(20, 20, 20))
    for i, line in enumerate(lines):
        d.text((70, y + i * lh), line, font=f, fill="white", stroke_width=2, stroke_fill=(0, 0, 0))
    fm = ImageFont.truetype(str(FONT_M), 30)
    d.text((70, H - 72), f"Tap to see the picks  »     {brand}", font=fm, fill=(235, 235, 235))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=90)
    return buf.getvalue()


# ── main ──────────────────────────────────────────────────────────────────────
def run(cfg: dict, dry: bool = False) -> int:
    c = cfg.get("pinterest", {})
    if not c.get("enabled", True):
        return 0
    need = missing("AMAZON_US_TAG") + ([] if dry else missing(
        "PINTEREST_APP_ID", "PINTEREST_APP_SECRET", "PINTEREST_REFRESH_TOKEN"))
    if need:
        log.info("pinterest: skipped, missing %s", need)
        return 0
    st = State(NAME)
    if st.posted_today() >= int(c.get("max_pins_per_day", 5)) and not dry:
        return 0
    boards = c["boards"]
    turn = st.get("turn", 0)
    board = boards[turn % len(boards)]

    idea = pin_idea(board, st.get("recent", []), c)
    domain = c.get("amazon_domain", "www.amazon.com")
    link = f"https://{domain}/s?k={quote_plus(idea['amazon_search'])}&tag={env('AMAZON_US_TAG')}"
    jpg = render_pin(pixabay_photo(idea["photo_query"]), idea["overlay"], idea.get("kicker", ""),
                     c.get("brand", ""), random.choice(c.get("accents", ["#FFD23F"])))
    out = ROOT / "output" / "pins"           # kept as a workflow artifact, not committed
    out.mkdir(parents=True, exist_ok=True)
    (out / f"pin-{turn}.jpg").write_bytes(jpg)

    if dry:
        log.info("[dry] pin %r → %s (image: output/pins/pin-%d.jpg)", idea["title"], link, turn)
        return 1
    tok = access_token()
    board_ids = ensure_boards(tok, boards, st)
    pin = api(tok, "POST", "/pins", json={
        "board_id": board_ids[board["name"]],
        "title": idea["title"][:100],
        "description": textwrap.shorten(idea["description"], 500),
        "link": link,
        "alt_text": idea.get("alt_text", "")[:500],
        "media_source": {"source_type": "image_base64", "content_type": "image/jpeg",
                         "data": base64.b64encode(jpg).decode()},
    })
    st.mark(f"pin:{pin.get('id')}", idea["title"], link, {"board": board["name"]})
    st.set("turn", turn + 1)
    st.save()
    log.info("pinned %s on %s", pin.get("id"), board["name"])
    return 1
