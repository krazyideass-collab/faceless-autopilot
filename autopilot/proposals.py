"""Weekly proposals that need the owner's approval before anything changes.

1. New long-video topics: trending YouTube content is scanned for subjects outside our category
   list; each idea comes with evidence (real videos and their views).
2. Skill upgrades: the engine compares its current results with what top content does and
   proposes concrete improvements, each with before/after facts.
The owner gets them on Telegram (@IronAgoraYT_bot) and replies "approve 2" or "reject 2".
Approved new topics join the rotation automatically; approved skill upgrades are recorded and
applied (config ones automatically, code ones by Claude in the next session). Nothing changes
without a yes, and a change is only proposed when the facts show it beats what we do now.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests

log = logging.getLogger(__name__)
YT = "https://www.googleapis.com/youtube/v3"


def _path(data_dir) -> Path:
    return Path(data_dir) / "proposals.json"


def load(data_dir) -> list[dict]:
    p = _path(data_dir)
    return json.loads(p.read_text()) if p.exists() else []


def save(data_dir, items: list[dict]) -> None:
    _path(data_dir).write_text(json.dumps(items, ensure_ascii=False, indent=1))


def add(data_dir, kind: str, title: str, evidence: str, details: dict) -> int:
    items = load(data_dir)
    nid = max([i["id"] for i in items] + [0]) + 1
    items.append({"id": nid, "kind": kind, "title": title, "evidence": evidence, "details": details,
                  "status": "pending", "created": date.today().isoformat()})
    save(data_dir, items)
    return nid


def decide(data_dir, nid: int, approve: bool) -> str:
    items = load(data_dir)
    for it in items:
        if it["id"] == nid:
            if it["status"] != "pending":
                return f"#{nid} was already {it['status']}."
            it["status"] = "approved" if approve else "rejected"
            it["decided"] = date.today().isoformat()
            save(data_dir, items)
            if approve and it["kind"] == "new_category":
                return f"✅ #{nid} approved: '{it['title']}' joins the long-video topic rotation from the next video."
            if approve:
                return f"✅ #{nid} approved: '{it['title']}'. It will be built in, then tracked against the old results."
            return f"❌ #{nid} rejected: '{it['title']}'. Nothing changes."
    return f"No proposal #{nid}."


def approved_categories(data_dir) -> dict[str, dict]:
    return {it["details"]["key"]: it["details"] for it in load(data_dir)
            if it["kind"] == "new_category" and it["status"] == "approved" and it.get("details", {}).get("key")}


TREND_PROMPT = """You scout YouTube for a faceless channel (Hindi + English; long videos and Shorts).
Our long-video categories already are: {cats}.
Never propose: religion, politics/elections, wars, real crime with victims, medical advice, adult content,
gambling, or anything needing a face on camera or copyrighted film/game footage.

Here are videos that are trending or breaking out right now (title | views | channel subscribers):
{videos}

Propose up to 4 NEW categories (not already in our list) that these show strong demand for and
that we could make well with stock/archive footage and narration. Return JSON only:
{{"ideas": [{{"key": "snake_case_key", "name": "Short name", "brief": "1-2 sentence brief for our writer",
  "queries_en": ["2 YouTube search phrases"], "queries_hi": ["2 Hindi/Hinglish search phrases"],
  "evidence": "which videos above prove demand, with their views", "why_us": "1 sentence"}}]}}"""


def trending_videos(token: str) -> list[dict]:
    H = {"Authorization": f"Bearer {token}"}
    out = []
    for region in ("IN", "US"):
        for cat in ("27", "28", "24", "22", "19", "20"):     # education, sci-tech, entertainment, people, travel, gaming
            r = requests.get(f"{YT}/videos", headers=H, timeout=30, params={
                "part": "snippet,statistics", "chart": "mostPopular", "regionCode": region,
                "videoCategoryId": cat, "maxResults": 15})
            for v in (r.json().get("items", []) if r.status_code < 400 else []):
                out.append({"title": v["snippet"]["title"], "views": int(v["statistics"].get("viewCount") or 0),
                            "channel": v["snippet"]["channelTitle"], "region": region})
    since = (datetime.now(timezone.utc) - timedelta(days=21)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for q in ("documentary", "explained", "story", "hindi documentary", "kahani", "facts"):
        r = requests.get(f"{YT}/search", headers=H, timeout=30, params={
            "part": "snippet", "q": q, "type": "video", "order": "viewCount", "publishedAfter": since,
            "videoDuration": "long", "maxResults": 15, "safeSearch": "strict"})
        for it in (r.json().get("items", []) if r.status_code < 400 else []):
            out.append({"title": it["snippet"]["title"], "views": None, "channel": it["snippet"]["channelTitle"],
                        "region": "search"})
    return out


SKILL_PROMPT = """You are the quality lead of an automated faceless video channel. Compare what we do now
with what is working for top channels, using ONLY the facts below, and propose up to 3 concrete skill
upgrades (writing, hooks, visuals, sound, pacing, topics, posting). Each must show, with numbers from
the facts, why it would beat our current result. If the facts don't show a clear win, propose nothing.
Never propose anything that costs money or adds a paid tool. Return JSON only:
{{"upgrades": [{{"title": "short name", "current": "what we do now + our number",
  "proposed": "the change", "evidence": "facts comparing them", "how_to_measure": "metric and target",
  "config": {{"optional dotted.config.key": "value, only if it is a simple setting change"}}}}]}}

OUR RESULTS:
{ours}

WHAT TOP CONTENT DOES (our research playbooks):
{playbook}

AUDIENCE INSIGHTS:
{audience}"""


def weekly(ctx, notify) -> list[int]:
    """Run the trend scan + skill review, store proposals, message the owner."""
    from .writer import LONG_CATEGORIES, _extract_json
    data = ctx.cfg.paths.data_dir
    new_ids = []
    token = None
    try:
        token = ctx.yt_token()
    except Exception:  # noqa: BLE001
        pass
    cats = sorted(set(LONG_CATEGORIES) | set(approved_categories(data)))
    pending_titles = {i["title"].lower() for i in load(data) if i["status"] in ("pending", "rejected")}
    if token:
        vids = trending_videos(token)
        lines = "\n".join(f"- {v['title'][:100]} | {v['views'] or '?'} | {v['channel']}" for v in vids[:150])
        try:
            ideas = _extract_json(ctx.llm().complete("Answer with JSON only.",
                                                     TREND_PROMPT.format(cats=", ".join(cats), videos=lines),
                                                     4000, 0.4)).get("ideas", [])
            for idea in ideas:
                if idea.get("key") in cats or idea.get("name", "").lower() in pending_titles:
                    continue
                new_ids.append(add(data, "new_category", idea["name"], idea.get("evidence", ""), {
                    "key": idea["key"], "brief": idea["brief"], "why": idea.get("why_us", ""),
                    "queries": {"en": idea.get("queries_en", []), "hi": idea.get("queries_hi", [])}}))
        except Exception as e:  # noqa: BLE001
            log.warning("trend proposals failed: %s", e)
    # skill review
    rd = Path(data) / "research"
    def rd_json(name):
        p = rd / name
        return p.read_text()[:3000] if p.exists() else "(none)"
    ours = "\n".join([rd_json("retention-hindi.json"), rd_json("retention-english.json")])
    playbook = "\n".join([rd_json("playbook-hindi.json"), rd_json("playbook-instagram.json"),
                          rd_json("playbook-youtube.json")])
    audience = "\n".join([rd_json("audience-hi.json"), rd_json("audience-en.json")])
    try:
        ups = _extract_json(ctx.llm().complete("Answer with JSON only.",
                                               SKILL_PROMPT.format(ours=ours, playbook=playbook, audience=audience),
                                               4000, 0.3)).get("upgrades", [])
        for u in ups:
            if u.get("title", "").lower() in pending_titles:
                continue
            new_ids.append(add(data, "skill_upgrade", u["title"],
                               f"Now: {u.get('current', '')}\nProposed: {u.get('proposed', '')}\nEvidence: {u.get('evidence', '')}\nMeasure: {u.get('how_to_measure', '')}",
                               {"config": u.get("config") or {}}))
    except Exception as e:  # noqa: BLE001
        log.warning("skill proposals failed: %s", e)
    items = {i["id"]: i for i in load(data)}
    if new_ids:
        msg = ["🧠 Weekly ideas for Iron Agora — reply 'approve N' or 'reject N':"]
        for n in new_ids:
            it = items[n]
            label = "New topic" if it["kind"] == "new_category" else "Skill upgrade"
            msg.append(f"\n#{n} {label}: {it['title']}\n{it['evidence'][:500]}")
        notify("\n".join(msg)[:4000])
    log.info("weekly proposals: %d new", len(new_ids))
    return new_ids
