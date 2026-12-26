"""Smart Deals USA, UK and UAE: one Telegram channel and one bot per country (set up 26 Dec 2026).

Same rules as Smart Deals India: real price drops only. Every post shows the price and the previous
price, cuts under min_discount_pct are skipped, and so is anything we saw cheaper in the last 30 days.

Deal sources per country (each switches itself on when its secrets exist):
  - eBay Partner Network, through eBay's free Browse API (USA, UK): EBAY_CLIENT_ID, EBAY_CLIENT_SECRET,
    EPN_CAMPAIGN_ID. Uses eBay's own "was" price (marketingPrice.originalPrice).
  - A JSON deal feed with prices, e.g. an Admitad product/coupon feed: DEALS_FEED_URL_US / _UK / _AE.
    Links in the feed already carry our tracking and are kept as they are.
  - Amazon links in that feed are rewritten with our tag: AMAZON_US_TAG, AMAZON_UK_TAG, AMAZON_AE_TAG.

Telegram secrets per country: TG_US_BOT_TOKEN, TG_UK_BOT_TOKEN, TG_AE_BOT_TOKEN. Channels are public
usernames in ventures.yaml (@smartdeals_usa_daily, @smartdeals_uk_daily, @smartdeals_uae_daily).
Nothing is ever invented: with no source switched on, a country posts nothing.
"""
from __future__ import annotations

import base64
import logging
import re
from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from .core import State, ask_json, env, esc, http, llm, tg
from .telegram_deals import ASIN, _num, _pick

log = logging.getLogger("ventures.regional")
_EBAY_TOKEN: dict[str, str] = {}


# ── sources ───────────────────────────────────────────────────────────────────
def ebay_token() -> str | None:
    cid, sec = env("EBAY_CLIENT_ID"), env("EBAY_CLIENT_SECRET")
    if not (cid and sec):
        return None
    if "t" in _EBAY_TOKEN:
        return _EBAY_TOKEN["t"]
    try:
        r = http("POST", "https://api.ebay.com/identity/v1/oauth2/token",
                 headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{sec}".encode()).decode(),
                          "Content-Type": "application/x-www-form-urlencoded"},
                 data={"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"})
        r.raise_for_status()
        _EBAY_TOKEN["t"] = r.json()["access_token"]
        return _EBAY_TOKEN["t"]
    except Exception as e:  # noqa: BLE001
        log.warning("ebay token failed: %s", e)
        return None


def ebay_deals(r: dict) -> list[dict]:
    """New, fixed-price eBay items that carry eBay's own previous price. Links come back already
    tagged with our EPN campaign (itemAffiliateWebUrl)."""
    market, camp = r.get("ebay_marketplace"), env("EPN_CAMPAIGN_ID")
    tok = ebay_token() if market and camp else None
    if not tok:
        return []
    out = []
    for q in r.get("search_terms", [])[:8]:
        try:
            res = http("GET", "https://api.ebay.com/buy/browse/v1/item_summary/search",
                       headers={"Authorization": f"Bearer {tok}", "X-EBAY-C-MARKETPLACE-ID": market,
                                "X-EBAY-C-ENDUSERCTX": f"affiliateCampaignId={camp}"},
                       params={"q": q, "limit": 50,
                               "filter": f"conditions:{{NEW}},buyingOptions:{{FIXED_PRICE}},deliveryCountry:{r['ship_to']}"})
            res.raise_for_status()
            items = res.json().get("itemSummaries", [])
        except Exception as e:  # noqa: BLE001
            log.warning("ebay %s %r failed: %s", market, q, e)
            continue
        for it in items:
            mp = it.get("marketingPrice") or {}
            price = _num((it.get("price") or {}).get("value"))
            was = _num((mp.get("originalPrice") or {}).get("value"))
            link = it.get("itemAffiliateWebUrl")
            if not (price and was and link) or (it.get("price") or {}).get("currency") != r["currency"]:
                continue
            fb = it.get("seller", {}).get("feedbackPercentage")
            if fb and _num(fb) and _num(fb) < 97:      # skip weaker sellers
                continue
            out.append({"title": it.get("title", ""), "detail": f"Sold on eBay by a seller with {fb}% positive feedback." if fb else "",
                        "link": link, "image": (it.get("image") or {}).get("imageUrl"),
                        "price": price, "mrp": was, "store": "eBay", "key": f"ebay:{it.get('legacyItemId') or it.get('itemId')}"})
    return out


def feed_deals(r: dict) -> list[dict]:
    """A JSON feed with prices (e.g. Admitad), secret DEALS_FEED_URL_<CC>. Amazon links get our tag;
    other links are kept, as the feed already carries our tracking."""
    url = env(f"DEALS_FEED_URL_{r['code']}")
    if not url:
        return []
    try:
        data = http("GET", url, timeout=40).json()
    except Exception as e:  # noqa: BLE001
        log.warning("%s feed failed: %s", r["code"], e)
        return []
    if isinstance(data, dict):
        data = _pick(data, "data", "deals", "products", "items", "result", "offers", "results") or []
    out = []
    for o in data if isinstance(data, list) else []:
        if not isinstance(o, dict):
            continue
        link = str(_pick(o, "url", "link", "product_url", "deeplink", "gotolink", "goto_link", "affiliate_url") or "")
        if not link:
            continue
        store = str(_pick(o, "store", "merchant", "store_name", "campaign_name", "advcampaign_name") or "")
        if any(h in urlparse(link).netloc.lower() for h in ("amazon.", "amzn.")):
            link = amazon_link(link, r)
            if not link:
                continue
            store = "Amazon"
        out.append({"title": str(_pick(o, "title", "name", "product_name") or ""),
                    "detail": re.sub(r"<[^>]+>", " ", str(_pick(o, "description", "desc") or ""))[:400],
                    "link": link, "image": _pick(o, "image", "image_url", "picture", "thumbnail"),
                    "price": _num(_pick(o, "price", "sale_price", "offer_price", "deal_price")),
                    "mrp": _num(_pick(o, "oldprice", "old_price", "original_price", "regular_price", "list_price", "mrp")),
                    "store": store or "the store",
                    "key": f"{r['code']}:" + re.sub(r"\W+", "-", link.lower())[-90:]})
    return out


def amazon_link(url: str, r: dict) -> str | None:
    tag, dom = env(r.get("amazon_tag_secret", "")), r.get("amazon_domain")
    m = ASIN.search(urlparse(url).path)
    if not (tag and dom and m and dom in urlparse(url).netloc.lower()):
        return None
    return f"https://{dom}/dp/{m.group(1).upper()}?tag={tag}"


# ── rules ─────────────────────────────────────────────────────────────────────
def local_now(r: dict) -> datetime:
    return datetime.now(ZoneInfo(r["timezone"]))


def price_check(d: dict, st: State, r: dict, min_pct: float) -> str | None:
    price, was = d.get("price"), d.get("mrp")
    if not price or not was or price >= was:
        return None
    pct = round((was - price) / was * 100)
    if pct < min_pct or pct > 90:          # >90% off is usually a listing error, not a deal
        return None
    hist = st.d.setdefault("prices", {})
    today = local_now(r).strftime("%Y-%m-%d")
    cutoff = (local_now(r) - timedelta(days=30)).strftime("%Y-%m-%d")
    seen = [(day, p) for day, p in hist.get(d["key"], []) if day >= cutoff]
    low = min((p for _, p in seen), default=None)
    if low is not None and price > low:
        return None
    hist[d["key"]] = (seen + [(today, price)])[-30:]
    if len(hist) > 4000:
        for k in list(hist)[: len(hist) - 4000]:
            hist.pop(k)
    cur = r["symbol"]
    line = f"<b>{cur}{price:,.2f}</b>  <s>{cur}{was:,.2f}</s>  ({pct}% off)"
    if seen:
        line += "\n✅ Lowest price we've tracked in 30 days"
    return line


def write_posts(deals: list[dict], r: dict) -> list[dict]:
    if llm() is None:
        return [{"headline": d["title"][:90], "line": d["detail"][:140], "keep": True} for d in deals]
    items = "\n".join(f"{i}. TITLE: {d['title']} | DETAILS: {d['detail'][:250]} | STORE: {d['store']}"
                      for i, d in enumerate(deals))
    res = ask_json(
        f"You write short, honest Telegram deal posts for shoppers in {r['country']}. Use ONLY facts in the "
        f"input: never invent prices, discounts, ratings, stock or delivery times. {r['spelling']} spelling. Return only JSON.",
        f"""Channel niche: {r['niche']}
For each deal return an object in a JSON list (same order):
{{"keep": true/false (false if not a real product, adult, unsafe, weapons, medicine or off-niche),
  "headline": "max 70 chars, one fitting emoji first, the product in plain words",
  "line": "max 120 chars: who it suits or why it is useful, no numbers"}}
Deals:
{items}""", max_tokens=2500, temperature=0.6)
    if not isinstance(res, list) or len(res) != len(deals):
        raise RuntimeError("AI returned a different number of posts")
    return res


def disclosure(r: dict) -> str:
    text = r.get("disclosure", "Affiliate links: we may earn a commission at no extra cost to you.")
    if env(r.get("amazon_tag_secret", "")):
        text += " As an Amazon Associate I earn from qualifying purchases."
    return text


def ensure_description(r: dict, st: State, token: str):
    """Keeps the channel's description in line with the programmes actually switched on."""
    want = f"{r['about']} {disclosure(r)}"[:255]
    if st.get("description") == want:
        return
    try:
        tg("setChatDescription", token=token, chat_id=r["channel"], description=want)
        st.set("description", want)
    except RuntimeError as e:
        log.warning("%s description not set: %s", r["code"], e)


# ── main ──────────────────────────────────────────────────────────────────────
def run_region(r: dict, dry: bool) -> int:
    token = env(r["bot_token_secret"])
    if not token:
        log.info("%s: skipped, no %s", r["code"], r["bot_token_secret"])
        return 0
    st = State(f"deals_{r['code'].lower()}")
    if not dry:
        ensure_description(r, st, token)
    h = local_now(r).hour
    q0, q1 = r.get("quiet_hours_local", [23, 7])
    quiet = (q0 <= h or h < q1) if q0 > q1 else (q0 <= h < q1)
    if quiet and not dry:
        log.info("%s: quiet hours (%02d:00 local)", r["code"], h)
        st.save()
        return 0
    day = local_now(r).strftime("%Y-%m-%d")
    counts = st.d.setdefault("local_counts", {})
    if counts.get(day, 0) >= int(r.get("max_posts_per_day", 12)):
        return 0

    block = [b.lower() for b in r.get("block_keywords", [])]
    min_pct = float(r.get("min_discount_pct", 30))
    fresh = []
    for d in feed_deals(r) + ebay_deals(r):
        text = f"{d['title']} {d['detail']}".lower()
        if any(b in text for b in block) or st.seen(d["key"]) or d["key"] in {x["key"] for x in fresh}:
            continue
        d["price_line"] = price_check(d, st, r, min_pct)
        if d["price_line"]:
            fresh.append(d)
    fresh.sort(key=lambda d: d["price"] / d["mrp"])           # biggest real cut first
    fresh = fresh[: int(r.get("max_posts_per_run", 2)) * 2]
    log.info("%s: %d fresh real price drops", r["code"], len(fresh))
    if not fresh:
        if not dry:
            st.save()
        return 0

    posts = write_posts(fresh, r)
    sent = 0
    for d, p in zip(fresh, posts):
        if sent >= int(r.get("max_posts_per_run", 2)):
            break
        if not p.get("keep", True):
            st.mark(d["key"], extra={"skipped": True})
            continue
        cap = (f"<b>{esc(p['headline'])}</b>\n{d['price_line']}\n{esc(p.get('line', ''))}\n\n"
               f"👉 <a href=\"{esc(d['link'])}\">Buy on {esc(d['store'])}</a>\n"
               f"<i>Price when posted; it can change.</i>\n\n<i>{esc(disclosure(r))}</i>")
        if dry:
            log.info("[dry %s] %s", r["code"], cap.replace("\n", " | "))
        else:
            try:
                if d.get("image"):
                    tg("sendPhoto", token=token, chat_id=r["channel"], photo=d["image"], caption=cap, parse_mode="HTML")
                else:
                    raise RuntimeError("no image")
            except RuntimeError:
                tg("sendMessage", token=token, chat_id=r["channel"], text=cap, parse_mode="HTML")
            counts[day] = counts.get(day, 0) + 1
        st.mark(d["key"], p["headline"], d["link"])
        sent += 1
    if not dry:
        st.d["local_counts"] = {k: v for k, v in counts.items() if k >= day[:7]}
        st.save()
    return sent


def run(cfg: dict, dry: bool = False) -> int:
    total = 0
    for code, r in (cfg.get("regional_deals") or {}).items():
        if not r.get("enabled", True):
            continue
        r = {**r, "code": code.upper()}
        try:
            total += run_region(r, dry)
        except Exception as e:  # noqa: BLE001  one country failing must not stop the others
            log.warning("%s failed: %s", r["code"], e)
    return total
