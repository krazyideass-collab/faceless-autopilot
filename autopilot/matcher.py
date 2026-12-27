"""Picks stock footage that actually matches what the narrator is saying.

For each scene:
  1. search several on-topic queries (specific → broad) for videos AND photos
  2. score candidates by how well their tags match the scene + topic keywords
  3. if a Gemini key is available, an AI "picture editor" looks at the thumbnails
     and picks the one that best illustrates the narration (or rejects them all)
  4. never falls back to unrelated footage: if nothing fits, it uses the best on-topic
     photo, then an earlier on-topic clip, then a branded animated background.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time

import requests

log = logging.getLogger(__name__)
PIXABAY = "https://pixabay.com/api"
PEXELS = "https://api.pexels.com"
STOP = set("a an the of in on at to for with and or is are was be by from into over under "
           "your you it its this that these those very really closeup close up shot view".split())


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", (text or "").lower()) if w not in STOP and len(w) > 2}


def _stem(w: str) -> str:
    return w[:-1] if w.endswith("s") and len(w) > 3 else w


# ───────────────────────── search ─────────────────────────

def _pixabay(query: str, key: str, kind: str, orientation: str) -> list[dict]:
    url = f"{PIXABAY}/videos/" if kind == "video" else f"{PIXABAY}/"
    params = {"key": key, "q": query[:100], "safesearch": "true", "per_page": 20}
    if kind == "photo":
        params.update(image_type="photo", min_width=1080,
                      orientation="vertical" if orientation == "portrait" else "horizontal")
    r = requests.get(url, params=params, timeout=30)
    r.raise_for_status()
    out = []
    for h in r.json().get("hits", []):
        if kind == "video":
            vids = h.get("videos", {})
            opts = [vids.get(k) for k in ("large", "medium") if (vids.get(k) or {}).get("url")]
            opts = [o for o in opts if o.get("width")]
            if not opts:
                continue
            opts.sort(key=lambda o: abs(max(o["width"], o["height"]) - 1920))
            thumb = next((vids[k].get("thumbnail") for k in ("small", "tiny", "medium")
                          if (vids.get(k) or {}).get("thumbnail")), None)
            out.append({"id": f"pbv{h['id']}", "kind": "video", "url": opts[0]["url"],
                        "thumb": thumb, "tags": h.get("tags", ""), "duration": h.get("duration", 0),
                        "portrait": opts[0]["height"] > opts[0]["width"],
                        "page": h.get("pageURL", ""), "author": h.get("user", ""), "source": "Pixabay"})
        else:
            out.append({"id": f"pbp{h['id']}", "kind": "photo", "url": h["largeImageURL"],
                        "thumb": h.get("webformatURL"), "tags": h.get("tags", ""), "duration": 999,
                        "portrait": h.get("imageHeight", 0) > h.get("imageWidth", 1),
                        "page": h.get("pageURL", ""), "author": h.get("user", ""), "source": "Pixabay"})
    return out


def _pexels(query: str, key: str, kind: str, orientation: str) -> list[dict]:
    hdr = {"Authorization": key}
    out = []
    if kind == "video":
        r = requests.get(f"{PEXELS}/videos/search", headers=hdr, timeout=30, params={
            "query": query, "orientation": orientation, "per_page": 15, "size": "medium"})
        r.raise_for_status()
        for v in r.json().get("videos", []):
            files = [f for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"
                     and f.get("width") and f.get("height")]
            if not files:
                continue
            files.sort(key=lambda f: abs(max(f["width"], f["height"]) - 1920))
            slug = v.get("url", "").rstrip("/").split("/")[-1]
            out.append({"id": f"pxv{v['id']}", "kind": "video", "url": files[0]["link"],
                        "thumb": v.get("image"), "tags": slug.replace("-", " "),
                        "duration": v.get("duration", 0),
                        "portrait": files[0]["height"] > files[0]["width"],
                        "page": v.get("url", ""), "author": v.get("user", {}).get("name", ""),
                        "source": "Pexels"})
    else:
        r = requests.get(f"{PEXELS}/v1/search", headers=hdr, timeout=30, params={
            "query": query, "orientation": orientation, "per_page": 15})
        r.raise_for_status()
        for p in r.json().get("photos", []):
            out.append({"id": f"pxp{p['id']}", "kind": "photo",
                        "url": p["src"].get("large2x") or p["src"]["original"],
                        "thumb": p["src"].get("medium"), "tags": p.get("alt", ""), "duration": 999,
                        "portrait": p.get("height", 0) > p.get("width", 1),
                        "page": p.get("url", ""), "author": p.get("photographer", ""),
                        "source": "Pexels"})
    return out


UA = {"User-Agent": "IronAgoraAutopilot/1.0 (krazyideass@gmail.com)"}
OK_LICENSES = ("public domain", "cc0", "pdm", "cc by", "cc-by")
SPACE_WORDS = {"space", "planet", "star", "galaxy", "nasa", "rocket", "moon", "mars", "earth", "astronaut",
               "sun", "satellite", "comet", "asteroid", "nebula", "jupiter", "saturn", "venus", "orbit",
               "universe", "telescope", "spacecraft", "eclipse", "meteor", "cosmos", "solar"}


def _wikimedia(query: str) -> list[dict]:
    """Free, real photos (history, places, people, machines): public domain / CC0 / CC BY(-SA) only."""
    r = requests.get("https://commons.wikimedia.org/w/api.php", headers=UA, timeout=30, params={
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrsearch": f"{query} filetype:bitmap", "gsrlimit": 10, "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920})
    r.raise_for_status()
    out = []
    for pg in (r.json().get("query", {}).get("pages") or {}).values():
        ii = (pg.get("imageinfo") or [{}])[0]
        meta = ii.get("extmetadata") or {}
        lic = (meta.get("LicenseShortName", {}).get("value") or "").lower()
        if ii.get("mime") not in ("image/jpeg", "image/png") or (ii.get("width") or 0) < 1200:
            continue
        if not any(l in lic for l in OK_LICENSES):
            continue
        author = re.sub(r"<[^>]+>", "", meta.get("Artist", {}).get("value", ""))[:60].strip()
        title = pg.get("title", "").replace("File:", "").rsplit(".", 1)[0]
        out.append({"id": f"wm{pg.get('pageid')}", "kind": "photo", "url": ii.get("thumburl") or ii["url"],
                    "thumb": ii.get("thumburl") or ii["url"], "tags": title.replace("_", " "),
                    "duration": 999, "portrait": (ii.get("height") or 0) > (ii.get("width") or 1),
                    "page": ii.get("descriptionurl", ""), "author": author, "license": lic.upper(),
                    "source": "Wikimedia Commons"})
    return out


def _nasa(query: str) -> list[dict]:
    """NASA's image library: public domain, stunning space imagery."""
    r = requests.get("https://images-api.nasa.gov/search", headers=UA, timeout=30,
                     params={"q": query, "media_type": "image", "page_size": 8})
    r.raise_for_status()
    out = []
    for it in (r.json().get("collection", {}).get("items") or [])[:8]:
        d = (it.get("data") or [{}])[0]
        thumb = ((it.get("links") or [{}])[0]).get("href", "")
        if not thumb:
            continue
        big = thumb.replace("~thumb.jpg", "~large.jpg")
        out.append({"id": f"nasa{d.get('nasa_id')}", "kind": "photo", "url": big, "thumb": thumb,
                    "tags": f"{d.get('title', '')} {' '.join(d.get('keywords') or [])}"[:200],
                    "duration": 999, "portrait": False, "page": f"https://images.nasa.gov/details/{d.get('nasa_id')}",
                    "author": "NASA", "license": "PUBLIC DOMAIN", "source": "NASA"})
    return out


def search(query: str, source: str, kind: str, orientation: str = "portrait") -> list[dict]:
    prov, key = source.split(":", 1) if ":" in source else ("pexels", source)
    out = []
    try:
        fn = _pixabay if prov == "pixabay" else _pexels
        out = fn(query, key, kind, orientation)
    except Exception as e:  # noqa: BLE001
        log.warning("stock search %r (%s) failed: %s", query, kind, e)
    if kind == "photo":                       # real-world photos the stock sites don't have
        for extra, when in ((_wikimedia, True), (_nasa, bool(_words(query) & SPACE_WORDS))):
            if not when:
                continue
            try:
                out += extra(query)
            except Exception as e:  # noqa: BLE001
                log.info("%s search %r failed: %s", extra.__name__, query, e)
    return out


# ───────────────────────── ranking ─────────────────────────

def _score(c: dict, must: set[str], nice: set[str], min_secs: float) -> float:
    tags = {_stem(w) for w in _words(c["tags"])}
    must_s, nice_s = {_stem(w) for w in must}, {_stem(w) for w in nice}
    c["scene_hit"] = bool(tags & must_s)
    c["topic_hit"] = bool(tags & nice_s)
    score = 3.0 * len(tags & must_s) + 1.0 * len(tags & nice_s)
    if c["kind"] == "video":
        score += 1.5                      # motion beats stills when equally relevant
        if c["duration"] < min(min_secs, 4):
            score -= 2
    if c.get("portrait"):
        score += 0.75                     # fills a vertical frame without heavy cropping
    return score


def _thumb_b64(url: str) -> str | None:
    try:
        r = requests.get(url, timeout=20)
        r.raise_for_status()
        if len(r.content) > 600_000:
            return None
        return base64.b64encode(r.content).decode()
    except Exception:  # noqa: BLE001
        return None


def ai_pick(narration: str, topic: str, cands: list[dict], gemini_key: str, model: str) -> int | None:
    """Ask Gemini (vision) which thumbnail best illustrates the line. Returns index, -1 = none fit."""
    parts = [{"text": (
        "You are a picture editor for a short educational video.\n"
        f"VIDEO TOPIC: {topic}\nNARRATION FOR THIS SHOT: \"{narration}\"\n\n"
        "Below are numbered candidate stock shots. Pick the ONE that a viewer would instantly "
        "connect with this narration (literal subject match first, then strong visual metaphor). "
        "Reject shots that are generic, off-topic, show text/watermarks, or would confuse the "
        "viewer. Reply with JSON only: {\"best\": <number or -1 if none fit>, \"why\": \"...\"}")}]
    shown = []
    for i, c in enumerate(cands):
        b64 = _thumb_b64(c["thumb"]) if c.get("thumb") else None
        if not b64:
            continue
        parts.append({"text": f"Shot {len(shown)} ({c['kind']}; tags: {c['tags'][:80]}):"})
        parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
        shown.append(i)
    if not shown:
        return None
    base = "https://generativelanguage.googleapis.com/v1beta"
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json",
                                 "maxOutputTokens": 1024}}
    models = [model, "gemini-flash-lite-latest", "gemini-flash-latest"]
    last = None
    for attempt in range(4):
        m = models[min(attempt, len(models) - 1)]
        try:
            r = requests.post(f"{base}/models/{m}:generateContent", params={"key": gemini_key},
                              json=body, timeout=60)
            if r.status_code in (429, 500, 503):
                last = f"{r.status_code}"
                time.sleep(15 * (attempt + 1))   # free tier: wait out the per-minute limit
                continue
            if r.status_code == 404:
                last = "404"
                continue
            r.raise_for_status()
            txt = "".join(p.get("text", "") for p in
                          (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", []))
            best = int(json.loads(txt[txt.find("{"): txt.rfind("}") + 1]).get("best", -1))
            if best < 0:
                return -1
            return shown[best] if best < len(shown) else None
        except Exception as e:  # noqa: BLE001
            last = str(e)[:120]
            time.sleep(5)
    log.warning("AI picture editor unavailable (%s) — using tag matching", last)
    return None


def choose(scene: dict, topic: str, visual_topic: str, source: str, min_secs: float,
           used: set, gemini_key: str | None, vision_model: str) -> dict | None:
    q1 = scene.get("visual_query") or visual_topic
    q2 = scene.get("alt_query") or ""
    q3 = visual_topic or topic
    must = _words(q1) | _words(q2)
    nice = _words(q3) | _words(topic)

    pool, seen = [], set()
    for q, kinds in ((q1, ("video", "photo")), (q2, ("video",)), (q3, ("video", "photo"))):
        if not q:
            continue
        for kind in kinds:
            for c in search(q, source, kind):
                if c["id"] in used or c["id"] in seen:
                    continue
                seen.add(c["id"])
                c["score"] = _score(c, must, nice, min_secs)
                pool.append(c)
    # only candidates that share at least one meaningful word with the scene/topic
    # tier 1: tags match this line's subject; tier 2: tags match the video's main subject
    relevant = sorted([c for c in pool if c["scene_hit"]], key=lambda c: -c["score"])
    if not relevant:
        relevant = sorted([c for c in pool if c["topic_hit"]], key=lambda c: -c["score"])
    if not relevant:
        return None
    shortlist = relevant[:6]
    if gemini_key:
        idx = ai_pick(scene.get("narration", ""), topic, shortlist, gemini_key, vision_model)
        if idx is None:                       # editor unavailable → best tag match
            pick = shortlist[0]
        elif idx >= 0:
            pick = shortlist[idx]
        else:                                 # editor rejected all → only a strong tag match
            pick = next((c for c in shortlist if c["scene_hit"] and c["score"] >= 6), None)
    else:
        pick = shortlist[0]
    if pick:
        used.add(pick["id"])
    return pick


# ───────────── batched mode: ONE AI call per video instead of one per scene ─────────────

def shortlist(scene: dict, topic: str, visual_topic: str, source: str, min_secs: float,
              used: set, orientation: str = "portrait") -> list[dict]:
    q1 = scene.get("visual_query") or visual_topic
    q2 = scene.get("alt_query") or ""
    q3 = visual_topic or topic
    must = _words(q1) | _words(q2)
    nice = _words(q3) | _words(topic)
    pool, seen = [], set()
    for q, kinds in ((q1, ("video", "photo")), (q2, ("video",)), (q3, ("video", "photo"))):
        if not q:
            continue
        for kind in kinds:
            for c in search(q, source, kind, orientation):
                if c["id"] in used or c["id"] in seen:
                    continue
                seen.add(c["id"])
                c["score"] = _score(c, must, nice, min_secs)
                pool.append(c)
    moving_first = orientation == "landscape"      # long videos: real motion beats still photos
    key = (lambda c: (c["kind"] != "video", -c["score"])) if moving_first else (lambda c: -c["score"])
    rel = sorted([c for c in pool if c["scene_hit"]], key=key)
    if not rel:
        rel = sorted([c for c in pool if c["topic_hit"]], key=key)
    if moving_first:      # long videos: 3 moving shots + 2 exact-subject photos (Wikimedia etc.) for the editor
        vids = [c for c in rel if c["kind"] == "video"][:3]
        photos = [c for c in rel if c["kind"] != "video"][:2]
        return vids + photos if photos else rel[:5]
    return rel[:4]


def ai_pick_all(scenes: list[dict], topic: str, lists: list[list[dict]], gemini_key: str,
                models: list[str]) -> list[int | None] | None:
    """One Gemini vision request that picks the best shot for every scene."""
    parts = [{"text": (
        "You are the picture editor for a short educational video.\n"
        f"VIDEO TOPIC: {topic}\n"
        "For each numbered scene below you get the narration line and up to 5 candidate stock "
        "shots (A-E). For every scene choose the shot a viewer would instantly connect with "
        "that exact line (literal subject first, then a strong visual metaphor). Be strict: a "
        "DIFFERENT animal, object, place or person than the one named is WRONG (a naked mole rat "
        "is not a star-nosed mole; a fox is not a mole); unrelated filler (buses for 'fast', "
        "fireworks for 'explosion' in a spy story) is wrong. Answer -1 when no shot truly fits; "
        "reject off-topic, generic, green-screen or text-covered shots.\n"
        "Reply with JSON only: {\"picks\": [\"A\" | \"B\" | \"C\" | \"D\" | \"E\" | -1, ...]} "
        "with exactly one entry per scene, in order.")}]
    letters = "ABCDE"
    index_map = []
    for i, (sc, cands) in enumerate(zip(scenes, lists)):
        parts.append({"text": f"\nSCENE {i + 1}: \"{sc.get('narration', '')}\""})
        shown = []
        for c in cands:
            b64 = _thumb_b64(c["thumb"]) if c.get("thumb") else None
            if not b64:
                continue
            parts.append({"text": f"Shot {letters[len(shown)]}:"})
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": b64}})
            shown.append(lists[i].index(c))
        index_map.append(shown)
    base = "https://generativelanguage.googleapis.com/v1beta"
    body = {"contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json",
                                 "maxOutputTokens": 2048}}
    last = None
    for attempt, m in enumerate(models * 2):
        try:
            r = requests.post(f"{base}/models/{m}:generateContent", params={"key": gemini_key},
                              json=body, timeout=120)
            if r.status_code in (429, 500, 503, 404):
                last = r.status_code
                time.sleep(10 if r.status_code != 404 else 0)
                continue
            r.raise_for_status()
            txt = "".join(p.get("text", "") for p in
                          (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", []))
            picks = json.loads(txt[txt.find("{"): txt.rfind("}") + 1]).get("picks", [])
            out = []
            for i, shown in enumerate(index_map):
                p = picks[i] if i < len(picks) else None
                if isinstance(p, str) and p.strip().upper()[:1] in letters:
                    k = letters.index(p.strip().upper()[:1])
                    out.append(shown[k] if k < len(shown) else None)
                elif p in (-1, "-1"):
                    out.append(-1)
                else:
                    out.append(None)
            return out
        except Exception as e:  # noqa: BLE001
            last = str(e)[:100]
    log.warning("AI picture editor unavailable (%s) — using tag matching", last)
    return None


def choose_all(scenes: list[dict], topic: str, visual_topic: str, source: str,
               lengths: list[float], gemini_key: str | None, models: list[str],
               orientation: str = "portrait") -> list[dict | None]:
    used: set = set()
    lists = []
    for sc, d in zip(scenes, lengths):
        sl = shortlist(sc, topic, visual_topic, source, d, used, orientation)
        lists.append(sl)
        if sl:
            used.add(sl[0]["id"])  # keep later scenes from all grabbing the same top hit
    ai = ai_pick_all(scenes, topic, lists, gemini_key, models) if gemini_key and any(lists) else None
    picks, taken = [], set()
    for i, sl in enumerate(lists):
        choice = None
        if ai is not None and ai[i] is not None:
            if ai[i] >= 0:
                choice = sl[ai[i]]
            else:
                choice = None      # editor said nothing fits: reuse earlier on-topic footage instead of a wrong shot
        elif sl:
            choice = sl[0]
        if choice and choice["id"] in taken:
            choice = next((c for c in sl if c["id"] not in taken), None)
        if choice:
            taken.add(choice["id"])
        picks.append(choice)
    return picks
