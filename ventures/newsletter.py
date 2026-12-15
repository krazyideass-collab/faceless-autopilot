"""AI-curated weekly newsletter (global audience, earns from sponsors / the platform's ad network).

Each run (weekly):
  1. reads the RSS feeds listed in ventures.yaml from the past N days
  2. AI picks the best stories and writes the issue IN ITS OWN WORDS with links to the sources
  3. creates it as a DRAFT on Beehiiv (if your plan allows API posting); otherwise it sends
     the finished issue to you on Telegram as an .html file to paste and send (about 1 minute)

Secrets: GEMINI_API_KEY or ANTHROPIC_API_KEY; optional BEEHIIV_API_KEY + BEEHIIV_PUBLICATION_ID;
         TG_BOT_TOKEN + TG_OWNER_CHAT_ID for the fallback delivery.
"""
from __future__ import annotations

import email.utils
import html
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from .core import ROOT, State, ask_json, env, http, notify, now_ist

log = logging.getLogger("ventures.newsletter")
NAME = "newsletter"
ATOM = "{http://www.w3.org/2005/Atom}"


def _date(s: str | None):
    if not s:
        return None
    try:
        return email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None


def collect(feeds: list[str], days: int) -> list[dict]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    items = []
    for feed in feeds:
        try:
            root = ET.fromstring(http("GET", feed, timeout=30).content)
        except Exception as e:  # noqa: BLE001
            log.warning("feed %s failed: %s", feed, e)
            continue
        entries = list(root.iter("item")) or list(root.iter(f"{ATOM}entry"))
        for it in entries[:40]:
            title = it.findtext("title") or it.findtext(f"{ATOM}title") or ""
            link = it.findtext("link") or ""
            if not link:
                el = it.find(f"{ATOM}link")
                link = el.get("href", "") if el is not None else ""
            when = _date(it.findtext("pubDate") or it.findtext(f"{ATOM}updated") or it.findtext(f"{ATOM}published"))
            if when and when.tzinfo and when < cutoff:
                continue
            summ = it.findtext("description") or it.findtext(f"{ATOM}summary") or ""
            summ = " ".join(re.sub(r"<[^>]+>", " ", html.unescape(summ)).split())[:300]
            if title and link:
                items.append({"title": " ".join(title.split()), "link": link.strip(), "summary": summ})
    seen, out = set(), []
    for i in items:
        if i["link"] not in seen:
            seen.add(i["link"])
            out.append(i)
    return out[:80]


SYSTEM = ("You are the editor of a respected weekly newsletter. You summarise stories IN YOUR OWN WORDS "
          "(never copy sentences), add a sharp 'why it matters' line, and link to the original source. "
          "Only use facts present in the inputs. Return only JSON.")


def write_issue(c: dict, items: list[dict], recent: list[str]) -> dict:
    listing = "\n".join(f"[{i}] {x['title']} — {x['summary']} ({x['link']})" for i, x in enumerate(items))
    return ask_json(SYSTEM, f"""Newsletter: {c['name']} — {c['tagline']}
Audience: {c.get('audience', 'busy professionals, global')}
Recent subject lines (don't repeat): {recent[:8]}
Pick the {c.get('stories', 6)} most useful stories from this week's items and write the issue.
JSON:
{{"subject": "max 60 chars, specific and curiosity-driven",
  "preview": "max 110 chars",
  "intro": "2-3 sentence friendly opener",
  "stories": [{{"idx": <item number>, "headline": "...", "summary": "2-3 sentences in your words",
               "why": "1 sentence: why it matters to the reader"}}],
  "tool_of_week": "1-2 sentences recommending one tool/resource mentioned in the items, or empty",
  "outro": "1 sentence sign-off"}}
Items:
{listing}""", max_tokens=4000, temperature=0.7)


def to_html(c: dict, issue: dict, items: list[dict]) -> str:
    e = html.escape
    parts = [f"<p>{e(issue['intro'])}</p>"]
    for s in issue["stories"]:
        try:
            src = items[int(s["idx"])]
        except (ValueError, IndexError, KeyError):
            continue
        parts.append(f"<h2>{e(s['headline'])}</h2><p>{e(s['summary'])}</p>"
                     f"<p><strong>Why it matters:</strong> {e(s['why'])}</p>"
                     f"<p><a href=\"{e(src['link'])}\">Read the source →</a></p>")
    if issue.get("tool_of_week"):
        parts.append(f"<h2>🛠 Tool of the week</h2><p>{e(issue['tool_of_week'])}</p>")
    parts.append(f"<p>{e(issue['outro'])}</p>")
    return "\n".join(parts)


def beehiiv_draft(issue: dict, body: str) -> str | None:
    key, pub = env("BEEHIIV_API_KEY"), env("BEEHIIV_PUBLICATION_ID")
    if not (key and pub):
        return None
    r = http("POST", f"https://api.beehiiv.com/v2/publications/{pub}/posts",
             headers={"Authorization": f"Bearer {key}"},
             json={"title": issue["subject"], "subtitle": issue["preview"], "body_content": body,
                   "status": "draft"})
    if r.status_code >= 400:
        log.warning("beehiiv draft not created (%s): %s", r.status_code, r.text[:200])
        return None
    return (r.json().get("data") or {}).get("id", "ok")


def run(cfg: dict, dry: bool = False) -> int:
    c = cfg.get("newsletter", {})
    if not c.get("enabled", True):
        return 0
    st = State(NAME)
    week = now_ist().strftime("%G-W%V")
    if st.seen(week) and not dry:
        return 0
    items = collect(c["feeds"], int(c.get("days", 7)))
    if len(items) < 4:
        log.info("newsletter: only %d items, skipping", len(items))
        return 0
    issue = write_issue(c, items, st.get("recent", []))
    body = to_html(c, issue, items)
    out = ROOT / "output" / "newsletter"
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{week}.html"
    f.write_text(f"<!doctype html><meta charset=utf-8><title>{html.escape(issue['subject'])}</title>"
                 f"<p><em>Preview: {html.escape(issue['preview'])}</em></p>{body}", encoding="utf-8")
    if dry:
        log.info("[dry] newsletter %r → %s", issue["subject"], f)
        return 1
    if beehiiv_draft(issue, body):
        notify(f"📰 Newsletter draft ready on Beehiiv: “{issue['subject']}”. Open Beehiiv → Posts → schedule it.")
    else:
        notify(f"📰 This week's issue: “{issue['subject']}”\nPreview text: {issue['preview']}\n"
               "Open the file, copy everything into a new post on your newsletter platform and send.", document=f)
    st.mark(week, issue["subject"])
    st.save()
    return 1
