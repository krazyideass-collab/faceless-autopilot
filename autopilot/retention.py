"""Learn from how long OUR viewers actually watch (not just view counts).

Sources:
- Instagram: ig_reels_avg_watch_time per Reel (works with the current token).
- YouTube: averageViewPercentage per Short via the YouTube Analytics API (needs the
  yt-analytics.readonly permission; skipped quietly until the channel is re-authorised).

The best- and worst-held videos (with their opening lines) go into every script prompt, so the
writer copies what keeps viewers watching and drops what makes them swipe away.
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from pathlib import Path

import requests

log = logging.getLogger(__name__)
ANALYTICS = "https://youtubeanalytics.googleapis.com/v2/reports"


def _path(cfg) -> Path:
    d = Path(cfg.paths.data_dir) / "research"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"retention-{cfg.platform}.json"


def youtube_view_percent(token: str, video_ids: list[str]) -> dict[str, dict]:
    """averageViewPercentage + averageViewDuration per video; {} when the permission is missing."""
    out: dict[str, dict] = {}
    for i in range(0, len(video_ids), 40):
        chunk = video_ids[i:i + 40]
        r = requests.get(ANALYTICS, params={
            "ids": "channel==MINE", "startDate": (date.today() - timedelta(days=60)).isoformat(),
            "endDate": date.today().isoformat(), "dimensions": "video",
            "metrics": "views,averageViewDuration,averageViewPercentage",
            "filters": "video==" + ",".join(chunk)},
            headers={"Authorization": f"Bearer {token}"}, timeout=30)
        if r.status_code in (401, 403):
            log.info("retention: YouTube Analytics not authorised yet (%s) — Instagram data only",
                     r.status_code)
            return {}
        if r.status_code >= 400:
            log.warning("retention: YouTube Analytics %s: %s", r.status_code, r.text[:200])
            return out
        for vid, views, dur, pct in r.json().get("rows", []):
            out[vid] = {"yt_views": views, "yt_avg_seconds": dur, "yt_view_pct": pct}
    return out


def collect(ctx) -> list[dict]:
    """Gather retention for this engine's recent posts and save it for the writer."""
    cfg, tr = ctx.cfg, ctx.tracker
    scope, args = tr._scope()
    rows = tr.db.execute(
        "SELECT * FROM posts WHERE kind='short' AND status IN ('posted','partial') "
        "AND created_at >= datetime('now','-30 days')" + scope + " ORDER BY id DESC", args).fetchall()
    yt_pct = {}
    yt_ids = [r["yt_id"] for r in rows if r["yt_id"]]
    if yt_ids:
        try:
            token = ctx.yt_token()
            if token:
                yt_pct = youtube_view_percent(token, yt_ids)
        except Exception as e:  # noqa: BLE001
            log.warning("retention: YouTube part failed: %s", e)
    ig = ctx.ig()
    items = []
    for r in rows:
        try:
            script = json.loads(r["script_json"] or "{}")
        except Exception:  # noqa: BLE001
            script = {}
        scenes = script.get("scenes") or []
        item = {"title": r["title"], "hook": scenes[0]["narration"] if scenes else "",
                "hook_text": script.get("hook_text", ""), "format": r["format"],
                "seconds": float(r["duration"] or 0)}
        item.update(yt_pct.get(r["yt_id"], {}))
        if ig and r["ig_id"]:
            s = ig.insights(r["ig_id"])
            ms = s.get("ig_reels_avg_watch_time")
            if ms and item["seconds"]:
                item["ig_avg_seconds"] = round(ms / 1000, 1)
                item["ig_watch_pct"] = round(100 * ms / 1000 / item["seconds"], 1)
        # one score: YouTube % viewed if we have it, else Instagram % watched
        score = item.get("yt_view_pct") or item.get("ig_watch_pct")
        if score:
            item["score"] = round(min(float(score), 150.0), 1)   # >100% = rewatched/looped
            items.append(item)
    items.sort(key=lambda x: x["score"], reverse=True)
    _path(cfg).write_text(json.dumps(items, ensure_ascii=False, indent=1))
    log.info("retention: %d videos scored (YouTube %d, Instagram %d)", len(items),
             sum(1 for i in items if "yt_view_pct" in i), sum(1 for i in items if "ig_watch_pct" in i))
    for i in items[:3] + items[-3:]:
        log.info("RETENTION %5.1f%% | %s | hook: %s", i["score"], i["title"][:60], i["hook"][:80])
    return items


def prompt_block(cfg) -> str:
    try:
        items = json.loads(_path(cfg).read_text())
    except Exception:  # noqa: BLE001
        return ""
    # a 2-minute Short is judged by seconds watched, not by the same % as a 30-second one
    items = [i for i in items if (i.get("seconds") or 0) <= 90]
    if len(items) < 6:
        return ""
    def line(i):
        return f'- {i["score"]:.0f}% watched — "{i["title"][:70]}" — opened with: "{i["hook"][:110]}"'
    best, worst = items[:5], items[-5:]
    return ("\n\nREAL WATCH-TIME DATA FROM OUR OWN CHANNEL (average % of each video watched):\n"
            "Held viewers best:\n" + "\n".join(map(line, best)) +
            "\nLost viewers fastest:\n" + "\n".join(map(line, worst)) +
            "\nStudy the difference (opening line, topic, pace, how fast the payoff comes). Write this "
            "video like the best ones and avoid what the worst ones did. These videos are ALREADY "
            "POSTED: never reuse their subject, title or opening line.\n")
