"""Telegram deals channel on autopilot (India).

Each run:
  1. collects fresh deals from the Flipkart Affiliate API (deal of the day + top offers)
     and from any RSS deal feeds you list in ventures.yaml
  2. keeps only Amazon.in / Flipkart products, rewrites the link with YOUR affiliate id
  3. skips anything already posted, anything outside your niche keywords, and quiet hours
  4. writes a short, honest one-liner with AI (never invents prices) and posts to your channel

Secrets: TG_BOT_TOKEN, TG_DEALS_CHANNEL (e.g. @gadgetloot_in; the bot must be an admin)
         AMAZON_IN_TAG (e.g. yourtag-21) and/or FLIPKART_AFFILIATE_ID + FLIPKART_AFFILIATE_TOKEN
"""
from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from urllib.parse import parse_qsl, quote_plus, urlencode, urlparse, urlunparse

from .core import State, ask_json, env, esc, http, llm, missing, now_ist, tg

log = logging.getLogger("ventures.deals")
NAME = "telegram_deals"
ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d|exec/obidos/ASIN)/([A-Z0-9]{10})", re.I)
MEDIA_NS = "{http://search.yahoo.com/mrss/}"


# ── sources ───────────────────────────────────────────────────────────────────
def flipkart_deals() -> list[dict]:
    aid, tok = env("FLIPKART_AFFILIATE_ID"), env("FLIPKART_AFFILIATE_TOKEN")
    if not (aid and tok):
        return []
    out = []
    base = "https://affiliate-api.flipkart.net/affiliate/offers/v1"
    for path, key in (("dotd", "dotdList"), ("top", "topOffersList")):
        try:
            r = http("GET", f"{base}/{path}/json",
                     headers={"Fk-Affiliate-Id": aid, "Fk-Affiliate-Token": tok})
            r.raise_for_status()
            for o in r.json().get(key, []):
                if str(o.get("availability", "LIVE")).upper() not in ("LIVE", "AVAILABLE", ""):
                    continue
                imgs = o.get("imageUrls") or []
                out.append({"title": o.get("title", ""), "detail": o.get("description", ""),
                            "url": o.get("url", ""), "image": imgs[-1]["url"] if imgs else None,
                            "source": "flipkart"})
        except Exception as e:  # noqa: BLE001
            log.warning("flipkart %s failed: %s", path, e)
    return out


def _num(x) -> float | None:
    """'₹1,299.00' / 1299 / '1299' → 1299.0; anything else → None."""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x) if x > 0 else None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(x))
    return float(m.group(0).replace(",", "")) if m else None


def _pick(o: dict, *keys):
    for k in keys:
        if o.get(k) not in (None, "", []):
            return o[k]
    return None


def feed_deals() -> list[dict]:
    """JSON deal feed with prices (INRDeals deal feed URL incl. token, in secret DEALS_FEED_URL).
    Field names vary between feeds, so the common spellings are all accepted."""
    url = env("DEALS_FEED_URL")
    if not url:
        return []
    try:
        data = http("GET", url, timeout=40).json()
    except Exception as e:  # noqa: BLE001
        log.warning("deal feed failed: %s", e)
        return []
    if isinstance(data, dict):
        data = _pick(data, "data", "deals", "products", "items", "result", "offers") or []
        if isinstance(data, dict):
            data = _pick(data, "data", "deals", "products", "items") or []
    out = []
    for o in data if isinstance(data, list) else []:
        if not isinstance(o, dict):
            continue
        price = _num(_pick(o, "offer_price", "sale_price", "deal_price", "price", "selling_price", "discounted_price"))
        mrp = _num(_pick(o, "mrp", "original_price", "regular_price", "list_price", "actual_price", "old_price"))
        link = _pick(o, "url", "link", "product_url", "deeplink", "landing_url", "affiliate_url")
        out.append({"title": str(_pick(o, "title", "name", "product_name", "deal_title") or ""),
                    "detail": re.sub(r"<[^>]+>", " ", str(_pick(o, "description", "desc", "details") or ""))[:400],
                    "links": [link] if link else [], "image": _pick(o, "image", "image_url", "img", "thumbnail"),
                    "price": price, "mrp": mrp,
                    "store_name": str(_pick(o, "store", "merchant", "store_name", "brand_store") or ""),
                    "source": "feed"})
    return out


def rss_deals(feeds: list[str]) -> list[dict]:
    out = []
    for feed in feeds or []:
        try:
            r = http("GET", feed, timeout=30)
            root = ET.fromstring(r.content)
        except Exception as e:  # noqa: BLE001
            log.warning("rss %s failed: %s", feed, e)
            continue
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            link = (it.findtext("link") or "").strip()
            desc = re.sub(r"<[^>]+>", " ", it.findtext("description") or "")
            img = None
            for tag in (f"{MEDIA_NS}content", f"{MEDIA_NS}thumbnail", "enclosure"):
                el = it.find(tag)
                if el is not None and el.get("url"):
                    img = el.get("url")
                    break
            if not img:
                m = re.search(r'<img[^>]+src="([^"]+)"', it.findtext("description") or "")
                img = m.group(1) if m else None
            # deal sites often put the store link inside the description
            links = [link] + re.findall(r'href="(https?://[^"]+)"', it.findtext("description") or "")
            out.append({"title": title, "detail": " ".join(desc.split())[:400], "links": links,
                        "image": img, "source": urlparse(feed).netloc})
    return out


# ── affiliate links ───────────────────────────────────────────────────────────
def _final_url(url: str) -> str:
    host = urlparse(url).netloc.lower()
    if any(h in host for h in ("amazon.", "flipkart.com")):
        return url
    try:  # short links (amzn.to, fkrt.it, deal-site redirectors)
        return http("HEAD", url, allow_redirects=True, timeout=20, tries=1).url
    except Exception:  # noqa: BLE001
        return url


def affiliate_link(url: str) -> tuple[str, str] | None:
    """→ (store, link with OUR affiliate id) or None if not a supported store."""
    url = _final_url(url)
    p = urlparse(url)
    host = p.netloc.lower()
    if "amazon.in" in host and env("AMAZON_IN_TAG"):
        m = ASIN.search(p.path)
        if not m:
            return None
        return "amazon", f"https://www.amazon.in/dp/{m.group(1).upper()}?tag={env('AMAZON_IN_TAG')}"
    if "flipkart.com" in host and env("FLIPKART_AFFILIATE_ID"):
        q = {k: v for k, v in parse_qsl(p.query) if k in ("pid", "lid", "marketplace")}
        q["affid"] = env("FLIPKART_AFFILIATE_ID")
        return "flipkart", urlunparse(("https", "www.flipkart.com", p.path, "", urlencode(q), ""))
    return None


def price_check(d: dict, st: State, min_pct: float) -> str | None:
    """Real-drop test. Returns the price line for the post, or None to skip.
    Needs a price and a previous price; skips small cuts and prices we have seen lower in 30 days."""
    price, mrp = d.get("price"), d.get("mrp")
    if not price or not mrp or price >= mrp:
        return None
    pct = round((mrp - price) / mrp * 100)
    if pct < min_pct:
        return None
    hist = st.d.setdefault("prices", {})
    today = now_ist().strftime("%Y-%m-%d")
    cutoff = (now_ist() - timedelta(days=30)).strftime("%Y-%m-%d")
    seen = [(day, p) for day, p in hist.get(d["key"], []) if day >= cutoff]
    low = min((p for _, p in seen), default=None)
    if low is not None and price > low:
        return None  # it was cheaper recently: not a real drop
    hist[d["key"]] = (seen + [(today, price)])[-30:]
    if len(hist) > 4000:
        for k in list(hist)[: len(hist) - 4000]:
            hist.pop(k)
    line = f"<b>₹{price:,.0f}</b>  <s>₹{mrp:,.0f}</s>  ({pct}% off)"
    if seen:
        line += "\n✅ Lowest price we've tracked in 30 days"
    return line


def deal_key(store: str, link: str) -> str:
    m = ASIN.search(link)
    if m:
        return f"amazon:{m.group(1).upper()}"
    q = dict(parse_qsl(urlparse(link).query))
    return f"{store}:{q.get('pid') or urlparse(link).path}"


# ── copywriting ───────────────────────────────────────────────────────────────
SYSTEM = ("You write punchy, honest Telegram deal posts for Indian shoppers. Use ONLY facts present in "
          "the input (never invent prices, discounts, ratings or stock). Hinglish-friendly simple English. "
          "Return only JSON.")


def write_posts(deals: list[dict], niche: str) -> list[dict]:
    if llm() is None:
        return [{"headline": d["title"][:90], "line": d["detail"][:140], "keep": True} for d in deals]
    items = "\n".join(f"{i}. TITLE: {d['title']} | DETAILS: {d['detail'][:250]}"
                      + (f" | PRICE: ₹{d['price']:,.0f} (was ₹{d['mrp']:,.0f})" if d.get("price") and d.get("mrp") else "")
                      for i, d in enumerate(deals))
    res = ask_json(SYSTEM, f"""Channel niche: {niche}
For each deal below return an object in a JSON list (same order):
{{"keep": true/false (false if it is not a real product deal, is adult/unsafe, or is off-niche),
  "headline": "max 70 chars, starts with one fitting emoji, product + the deal fact from the input",
  "line": "max 120 chars: who it's for / why it's worth it, no invented numbers"}}
Deals:
{items}""", max_tokens=2500, temperature=0.7)
    if not isinstance(res, list) or len(res) != len(deals):
        raise RuntimeError("AI returned a different number of posts")
    return res


def ai_pick(c: dict, st: State, dry: bool) -> int:
    """No fresh store deals → post one AI 'smart pick' that links to a live Amazon.in search
    (current prices are on Amazon's page, so nothing is invented). Needs only AMAZON_IN_TAG."""
    p = c.get("ai_picks", {})
    if not p.get("enabled", True) or not env("AMAZON_IN_TAG") or llm() is None:
        return 0
    picks_today = st.d.setdefault("pick_counts", {})
    day = now_ist().strftime("%Y-%m-%d")
    if picks_today.get(day, 0) >= int(p.get("per_day", 6)):
        return 0
    idea = ask_json(SYSTEM, f"""Channel niche: {c.get('niche')}
Month: {now_ist():%B %Y} (think festivals, seasons, exams, sales events in India)
Recent posts (don't repeat): {st.get('recent', [])[:40]}
Suggest ONE product category Indian shoppers are actively buying right now that fits the niche.
JSON: {{"headline": "max 70 chars, starts with an emoji, e.g. '🎧 Best budget earbuds right now'",
        "line": "max 160 chars: 2 buying tips (what spec to look for), no prices or brand claims",
        "search": "3-6 word Amazon.in search phrase",
        "photo": "2-3 word stock photo search"}}""", max_tokens=600, temperature=0.95)
    link = f"https://www.amazon.in/s?k={quote_plus(idea['search'])}&tag={env('AMAZON_IN_TAG')}"
    cap = (f"<b>{esc(idea['headline'])}</b>\n{esc(idea['line'])}\n\n"
           f"👉 <a href=\"{esc(link)}\">See today's prices on Amazon</a>\n\n"
           f"<i>{esc(c.get('disclosure', 'Affiliate link: we may earn a commission.'))}</i>")
    if dry:
        log.info("[dry] pick: %s", cap.replace("\n", " | "))
        return 1
    photo = _pixabay_bytes(idea.get("photo", idea["search"]))
    if photo:
        tg("sendPhoto", chat_id=env("TG_DEALS_CHANNEL"), caption=cap, parse_mode="HTML",
           files={"photo": ("pick.jpg", photo)})
    else:
        tg("sendMessage", chat_id=env("TG_DEALS_CHANNEL"), text=cap, parse_mode="HTML")
    picks_today[day] = picks_today.get(day, 0) + 1
    st.d["pick_counts"] = {k: v for k, v in picks_today.items() if k >= day[:8]}  # keep this month
    st.mark(f"pick:{day}:{idea['search']}", idea["headline"], link)
    st.save()
    return 1


def _pixabay_bytes(q: str) -> bytes | None:
    key = env("PIXABAY_API_KEY")
    if not key:
        return None
    try:
        hits = http("GET", "https://pixabay.com/api/", params={
            "key": key, "q": q[:100], "image_type": "photo", "safesearch": "true", "per_page": 10}).json().get("hits", [])
        return http("GET", hits[0]["webformatURL"]).content if hits else None
    except Exception:  # noqa: BLE001
        return None


# ── main ──────────────────────────────────────────────────────────────────────
def run(cfg: dict, dry: bool = False) -> int:
    c = cfg.get("telegram_deals", {})
    if not c.get("enabled", True):
        return 0
    need = missing("TG_BOT_TOKEN", "TG_DEALS_CHANNEL")
    if need or not (env("AMAZON_IN_TAG") or env("FLIPKART_AFFILIATE_ID")):
        log.info("deals: skipped, missing %s", need or ["AMAZON_IN_TAG or FLIPKART_AFFILIATE_ID"])
        return 0
    h = now_ist().hour
    q0, q1 = c.get("quiet_hours_ist", [0, 7])
    if q0 <= h < q1 and not dry:
        log.info("deals: quiet hours")
        return 0
    st = State(NAME)
    if st.posted_today() >= c.get("max_posts_per_day", 24):
        return 0

    kw = [k.lower() for k in c.get("niche_keywords", [])]
    block = [k.lower() for k in c.get("block_keywords", [])]
    fresh = []
    min_pct = float(c.get("min_discount_pct", 30))
    need_price = bool(c.get("require_price", True))
    for d in feed_deals() + flipkart_deals() + rss_deals(c.get("rss_feeds", [])):
        text = f"{d['title']} {d['detail']}".lower()
        if kw and not any(k in text for k in kw):
            continue
        if any(b in text for b in block):
            continue
        links = d.pop("links", [d.get("url")])
        for link in links:
            got = affiliate_link(link) if link else None
            if got:
                d["store"], d["link"] = got
                d["key"] = deal_key(*got)
                break
        if not d.get("link") and d["source"] == "feed" and links and links[0]:
            # INRDeals feed links already carry our publisher tracking: keep them as they are
            d["store"], d["link"] = "other", links[0]
            d["key"] = "feed:" + re.sub(r"\W+", "-", d["title"].lower())[:80]
        if not d.get("link") or st.seen(d["key"]) or d["key"] in {x["key"] for x in fresh}:
            continue
        d["price_line"] = price_check(d, st, min_pct)
        if need_price and not d["price_line"]:
            continue
        fresh.append(d)
    fresh = fresh[: int(c.get("max_posts_per_run", 3)) * 2]
    log.info("deals: %d fresh candidates", len(fresh))
    if not fresh:
        if not dry:
            st.save()  # keep the price history
        return ai_pick(c, st, dry)

    posts = write_posts(fresh, c.get("niche", "best online deals in India"))
    sent = 0
    for d, p in zip(fresh, posts):
        if sent >= int(c.get("max_posts_per_run", 3)):
            break
        if not p.get("keep", True):
            st.mark(d["key"], extra={"skipped": True})
            continue
        store = {"amazon": "Amazon", "flipkart": "Flipkart"}.get(d["store"]) or d.get("store_name") or "the store"
        price_line = f"{d['price_line']}\n" if d.get("price_line") else ""
        cap = (f"<b>{esc(p['headline'])}</b>\n{price_line}{esc(p.get('line', ''))}\n\n"
               f"👉 <a href=\"{esc(d['link'])}\">{'Buy' if price_line else 'Check price'} on {store}</a>\n"
               f"<i>Price when posted; it can change.</i>\n\n"
               f"<i>{esc(c.get('disclosure', 'Affiliate link: we may earn a commission.'))}</i>")
        if dry:
            log.info("[dry] %s", cap.replace("\n", " | "))
        else:
            sent_photo = False
            if d.get("image"):
                try:
                    tg("sendPhoto", chat_id=env("TG_DEALS_CHANNEL"), photo=d["image"],
                       caption=cap, parse_mode="HTML")
                    sent_photo = True
                except RuntimeError as e:  # bad/blocked image URL → text post instead
                    log.warning("photo post failed, sending text: %s", e)
            if not sent_photo:
                tg("sendMessage", chat_id=env("TG_DEALS_CHANNEL"), text=cap, parse_mode="HTML")
        st.mark(d["key"], p["headline"], d["link"])
        sent += 1
    if not dry:
        st.save()
    return sent
