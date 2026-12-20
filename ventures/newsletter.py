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

from .core import DATA, ROOT, State, ask_json, env, http, notify, now_ist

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


PRO_SYSTEM = ("You write the paid members' edition of a weekly AI newsletter. Members pay for practical, hands-on value: "
              "workflows they can copy today, exact prompts, honest tool verdicts. Use only facts present in the inputs, "
              "write in your own words, never invent prices, features or numbers. Return only JSON.")


def write_pro_issue(c: dict, items: list[dict], free_subject: str) -> dict:
    listing = "\n".join(f"[{i}] {x['title']} — {x['summary']} ({x['link']})" for i, x in enumerate(items))
    return ask_json(PRO_SYSTEM, f"""Members' edition of {c['name']} (this week's free issue: "{free_subject}").
Audience: {c.get('audience', 'busy professionals, global')}
Write:
{{"subject": "max 60 chars, starts with 'Pro: '",
  "intro": "2 sentences",
  "workflows": [{{"title": "...", "who": "who it's for", "steps": ["3-5 concrete steps"],
                  "prompt": "a ready-to-copy prompt the reader can paste into an AI assistant", "idx": <item number it builds on, or -1>}}],
  "verdict": {{"idx": <item number>, "tool": "name", "use_if": "1-2 sentences", "skip_if": "1-2 sentences"}},
  "ignore": "1-2 sentences on one overhyped story this week and why readers can skip it (from the items)",
  "outro": "1 sentence"}}
Give exactly 3 workflows.
Items:
{listing}""", max_tokens=5000, temperature=0.6)


def pro_to_html(issue: dict, items: list[dict]) -> str:
    e = html.escape

    def src(i):
        try:
            return items[int(i)]["link"] if int(i) >= 0 else ""
        except (ValueError, IndexError, TypeError):
            return ""
    parts = [f"<p>{e(issue['intro'])}</p>"]
    for n, w in enumerate(issue.get("workflows", [])[:3], 1):
        steps = "".join(f"<li>{e(x)}</li>" for x in w.get("steps", []))
        link = src(w.get("idx", -1))
        parts.append(f"<h2>Workflow {n}: {e(w['title'])}</h2><p><em>For: {e(w.get('who', ''))}</em></p><ol>{steps}</ol>"
                     f"<p><strong>Copy this prompt:</strong></p><pre style=\"white-space:pre-wrap\">{e(w.get('prompt', ''))}</pre>"
                     + (f"<p><a href=\"{e(link)}\">Background →</a></p>" if link else ""))
    v = issue.get("verdict") or {}
    if v.get("tool"):
        link = src(v.get("idx", -1))
        parts.append(f"<h2>Tool verdict: {e(v['tool'])}</h2><p><strong>Use it if:</strong> {e(v.get('use_if', ''))}</p>"
                     f"<p><strong>Skip it if:</strong> {e(v.get('skip_if', ''))}</p>" + (f"<p><a href=\"{e(link)}\">Source →</a></p>" if link else ""))
    if issue.get("ignore"):
        parts.append(f"<h2>Safe to ignore this week</h2><p>{e(issue['ignore'])}</p>")
    parts.append(f"<p>{e(issue['outro'])}</p>")
    return "\n".join(parts)


def upsell(c: dict) -> str:
    p = c.get("pro") or {}
    if not (p.get("enabled") and p.get("url")):
        return ""
    e = html.escape
    return (f"<hr><p><strong>Want the hands-on version?</strong> {e(p.get('name', 'Pro'))} members get a second issue every "
            f"Friday: 3 copy-paste AI workflows with ready prompts, an honest tool verdict and what to ignore. "
            f"{e(p.get('price_label', ''))}. <a href=\"{e(p['url'])}\">Join here →</a></p>")


def run_pro(c: dict, items: list[dict], free_subject: str, week: str, dry: bool) -> None:
    p = c.get("pro") or {}
    if not p.get("enabled"):
        return
    issue = write_pro_issue(c, items, free_subject)
    out = ROOT / "output" / "newsletter"
    f = out / f"{week}-pro.html"
    f.write_text(f"<!doctype html><meta charset=utf-8><title>{html.escape(issue['subject'])}</title>"
                 f"{pro_to_html(issue, items)}", encoding="utf-8")
    if dry:
        log.info("[dry] pro issue %r → %s", issue["subject"], f)
        return
    notify(f"⭐ Members' issue: “{issue['subject']}”\nGumroad → Emails → New email → send to customers of "
           f"“{p.get('name', 'Pro')}”, paste the file's contents, Publish (about 1 minute).", document=f)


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
    body = to_html(c, issue, items) + upsell(c)
    out = ROOT / "output" / "newsletter"
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{week}.html"
    f.write_text(f"<!doctype html><meta charset=utf-8><title>{html.escape(issue['subject'])}</title>"
                 f"<p><em>Preview: {html.escape(issue['preview'])}</em></p>{body}", encoding="utf-8")
    keep = DATA / "newsletter"                 # a copy in the repo, so past issues can be reused
    keep.mkdir(parents=True, exist_ok=True)
    (keep / f.name).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
    if dry:
        log.info("[dry] newsletter %r → %s", issue["subject"], f)
        run_pro(c, items, issue["subject"], week, dry)
        return 1
    if beehiiv_draft(issue, body):
        notify(f"📰 Newsletter draft ready on Beehiiv: “{issue['subject']}”. Open Beehiiv → Posts → schedule it.")
    else:
        notify(f"📰 This week's issue: “{issue['subject']}”\nPreview text: {issue['preview']}\n"
               "Open the file, copy everything into a new post on your newsletter platform and send.", document=f)
    try:
        run_pro(c, items, issue["subject"], week, dry)
    except Exception as ex:  # the free issue already went out; don't fail the week over the members' issue
        log.warning("pro issue failed: %s", ex)
    st.mark(week, issue["subject"])
    st.save()
    return 1
