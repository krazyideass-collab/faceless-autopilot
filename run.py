#!/usr/bin/env python3
"""Faceless Autopilot — daily executor.

  python run.py daily              # trends → script → render → post (YouTube + Instagram) → track
  python run.py daily --dry-run    # everything except posting
  python run.py demo               # offline render test, no API keys needed
  python run.py mix [--dry-run]    # force a long-form music mix today
  python run.py stats              # refresh views/likes for posted videos
  python run.py dashboard          # rebuild data/dashboard.html + data/tracker.csv
  python run.py ready --ready-id X --ready-sha S   # post one finished, approved video (autopilot/ready.py)
"""
from __future__ import annotations

import argparse
import json
import os
import logging
import shutil
import sys
import traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from autopilot.dedupe import load_posted
from autopilot import brand, dashboard, dedupe, music, render, research, seo, trends, writer
from autopilot import youtube as yt
from autopilot.config import for_platform, load_config, secret
from autopilot.instagram import IG
from autopilot.facebook import FBPage
from autopilot.tracker import Tracker
from autopilot.voice import resolve_provider

log = logging.getLogger("autopilot")


class Ctx:
    def __init__(self, dry_run: bool = False, demo: bool = False, platform: str | None = None):
        self.cfg = for_platform(load_config(), platform)
        self.dry, self.demo = dry_run, demo
        self.tracker = Tracker(self.cfg.paths.data_dir)
        self.tracker.platform = self.cfg.platform
        tz = ZoneInfo(self.cfg.channel.get("timezone", "Asia/Kolkata"))
        self.today = datetime.now(tz)
        self.out = Path(self.cfg.paths.output_dir) / self.today.strftime("%Y-%m-%d")
        self.out.mkdir(parents=True, exist_ok=True)
        self.keys = {k: secret(k, required=False) for k in (
            "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY", "ELEVENLABS_API_KEY",
            "YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN", "YOUTUBE_API_KEY",
            "IG_USER_ID", "IG_ACCESS_TOKEN", "FB_PAGE_ID")}
        sealed_yt = Path(self.cfg.paths.data_dir) / "yt_refresh.sealed"
        if self.cfg.platform == "hindi" and (Path(self.cfg.paths.data_dir) / "yt_refresh_hindi.sealed").exists():
            sealed_yt = Path(self.cfg.paths.data_dir) / "yt_refresh_hindi.sealed"   # Iron Agora Hindi channel
        if sealed_yt.exists() and self.keys["YT_CLIENT_SECRET"]:   # renewed sign-in (adds watch-time access)
            try:
                from autopilot.sealed import unseal
                self.keys["YT_REFRESH_TOKEN"] = unseal(sealed_yt.read_text(), self.keys["YT_CLIENT_SECRET"])
            except Exception as e:  # noqa: BLE001
                log.warning("renewed YouTube sign-in could not be opened (%s) — using the old one", e)
        self._yt_token = None
        self._llm = None

    def stock(self) -> str | None:
        """Stock footage source: Pexels if a key exists, else Pixabay."""
        if self.demo:
            return None
        if self.keys["PEXELS_API_KEY"]:
            return "pexels:" + self.keys["PEXELS_API_KEY"]
        if self.keys["PIXABAY_API_KEY"]:
            return "pixabay:" + self.keys["PIXABAY_API_KEY"]
        log.warning("no stock footage key — using animated backgrounds")
        return None

    def logo(self):
        if not hasattr(self, "_logo"):
            self._logo = brand.get_logo(self.cfg.paths.data_dir,
                                        None if self.demo else self._safe_yt_token)
            if self._logo:
                log.info("watermark: %s", self._logo.name)
        return self._logo

    def _safe_yt_token(self):
        try:
            return self.yt_token()
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube token unavailable: %s", e)
            return None

    def llm(self):
        if self._llm is None:
            self._llm = writer.LLM(self.cfg, self.keys["ANTHROPIC_API_KEY"], self.keys["GEMINI_API_KEY"],
                                   [os.environ.get("GEMINI_API_KEY_2", "")])
        return self._llm

    def yt_token(self) -> str | None:
        """Google access tokens last 1 hour and a long-video render can take longer, so refresh
        the token whenever it's older than 40 minutes (this caused the 16 Dec deep-dive 401)."""
        import time
        stale = time.time() - getattr(self, "_yt_token_at", 0) > 40 * 60
        if (self._yt_token is None or stale) and all(self.keys[k] for k in
                                                     ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
            self._yt_token = yt.access_token(self.keys["YT_CLIENT_ID"],
                                             self.keys["YT_CLIENT_SECRET"],
                                             self.keys["YT_REFRESH_TOKEN"])
            self._yt_token_at = time.time()
        return self._yt_token

    def ig(self) -> IG | None:
        if self.keys["IG_USER_ID"] and self.keys["IG_ACCESS_TOKEN"]:
            return IG(self.keys["IG_USER_ID"], self.keys["IG_ACCESS_TOKEN"],
                      self.cfg.publish.graph_api_version)
        return None


def _rotate(items: list, n: int):
    return items[n % len(items)]


def choose_format(cfg, tr, n: int) -> dict:
    """Learn from results: mostly pick formats that earned the most shares/comments/views on this
    engine, keep exploring 30% of the time and until every format has 2+ measured posts."""
    import random
    formats = list(cfg.formats)
    scores = tr.format_scores()
    last = tr.last_format()
    pool = [f for f in formats if f["id"] != last] or formats
    untested = [f for f in pool if len(scores.get(f["id"], [])) < 2]
    if untested or random.random() < 0.3:
        return untested[n % len(untested)] if untested else random.choice(pool)
    avg = {f["id"]: sum(scores[f["id"]]) / len(scores[f["id"]]) for f in pool}
    best = max(avg.values()) or 1.0
    weights = [max(0.05, avg[f["id"]] / best) ** 3 for f in pool]   # sharpen toward winners
    pick = random.choices(pool, weights=weights)[0]
    log.info("format scores %s → %s", {k: round(v, 2) for k, v in avg.items()}, pick["id"])
    return pick


def _compose_description(cfg, script: dict, extra_credits: str) -> str:
    if script.get("seo"):
        tags = " ".join(script["seo"]["yt_hashtags"])
    else:
        tags = " ".join(dict.fromkeys(list(script.get("hashtags", [])) + list(cfg.channel.hashtags)))
    engage = "\n".join(cfg.channel.get("engagement_lines", []))
    lead = []
    if script.get("series_part") == 2 and script.get("series_part1_url"):
        lead = [f"▶ Part 1: {script['series_part1_url']}", ""]
    elif script.get("series_part") == 1:
        lead = ["▶ Part 2 is next on the channel — subscribe so you don't miss it.", ""]
    parts = [*lead, script["description"].strip(), "", engage, "", cfg.channel.call_to_action, "", tags]
    if extra_credits:
        parts.append(extra_credits)
    return "\n".join(parts).strip()


def _publish(ctx: Ctx, post_id: int, video: Path, title: str, description: str,
             tags: list[str], ig_caption: str | None, category: str,
             thumbnail: Path | None = None, first_comment: str | None = None) -> None:
    cfg, results, errors = ctx.cfg, {}, []
    from autopilot import qa
    problems = qa.check(video, title, description, qa.load_script(video),
                        short_max=float(cfg.render.get("max_short_seconds", 60)) + 26)
    if problems:
        msg = "; ".join(problems)
        log.error("CHECKER blocked %s: %s", video.name, msg)
        ctx.tracker.update(post_id, status="blocked by checker", error=msg[:900])
        try:
            from autopilot.inbox import Inbox
            tok = os.environ.get("YT_INBOX_BOT_TOKEN")
            if tok:
                Inbox(tok, cfg.paths.data_dir, label="youtube")._say(
                    f"⛔ Not uploaded ({cfg.platform}): {title[:80]}\nChecker found: {msg[:600]}")
        except Exception:  # noqa: BLE001
            pass
        return
    log.info("CHECKER passed %s", video.name)
    kind = getattr(ctx, "_kind", None)
    gated = kind in ((cfg.get("approval") or {}).get("kinds") or []) and not getattr(ctx, "approved", False)
    if gated and not ctx.dry:
        return _publish_for_approval(ctx, post_id, video, title, description, tags, category,
                                     thumbnail, first_comment, kind)
    if ctx.dry:
        ctx.tracker.update(post_id, status="rendered (dry run)")
        log.info("dry run — not posting %s", video.name)
        return
    if cfg.publish.youtube:
        try:
            token = ctx.yt_token()
            if not token:
                raise RuntimeError("YouTube credentials not set")
            r = yt.upload(token, video, title, description, tags, category,
                          os.environ.get("YT_PRIVACY_OVERRIDE") or cfg.publish.youtube_privacy, cfg.safety.made_for_kids,
                          cfg.safety.disclose_synthetic_media,
                          "hi" if cfg.channel.language in ("hi", "hinglish") else "en")
            # save the id at once: a hiccup in the extras below must never lead to a second upload
            ctx.tracker.update(post_id, yt_id=r["id"], yt_url=r["url"])
            if thumbnail and thumbnail.exists():
                yt.set_thumbnail(token, r["id"], thumbnail)
            if first_comment:
                yt.comment(token, r["id"], first_comment)
            series = (cfg.get("playlists") or {}).get(getattr(ctx, "_series", None) or "")
            if series:
                yt.add_to_playlist(token, series["title"], r["id"],
                                   Path(cfg.paths.data_dir) / ("playlists-hindi.json" if cfg.platform == "hindi" else "playlists.json"), series.get("description", ""))
            ctx.tracker.update(post_id, yt_id=r["id"], yt_url=r["url"])
            results["youtube"] = r
            log.info("YouTube ✓ %s", r["url"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"YouTube: {e}")
            log.error("YouTube failed: %s", e)
    if cfg.publish.instagram and ig_caption is not None:
        try:
            ig = ctx.ig()
            if not ig:
                raise RuntimeError("Instagram credentials not set")
            r = ig.publish_reel(video, ig_caption, cfg.publish.instagram_share_to_feed,
                                trial=cfg.publish.get("instagram_trial") or None,
                                collaborators=getattr(ctx, "collab_override", None) or cfg.publish.get("instagram_collaborators") or None)
            ctx.tracker.update(post_id, ig_id=r["id"], ig_url=r["url"])
            results["instagram"] = r
            log.info("Instagram ✓ %s", r["url"] or r["id"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"Instagram: {e}")
            log.error("Instagram failed: %s", e)
    if cfg.publish.get("facebook") and ig_caption is not None:
        try:
            if not ctx.keys["IG_ACCESS_TOKEN"]:
                raise RuntimeError("Page token not set")
            fb = FBPage(ctx.keys["IG_ACCESS_TOKEN"], ctx.keys["FB_PAGE_ID"], cfg.publish.graph_api_version)
            r = fb.publish_reel(video, ig_caption)
            ctx.tracker.update(post_id, fb_id=r["id"], fb_url=r["url"])
            results["facebook"] = r
            log.info("Facebook ✓ %s", r["url"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"Facebook: {e}")
            log.error("Facebook failed: %s", e)
    wanted = int(bool(cfg.publish.youtube)) + int(bool(cfg.publish.instagram and ig_caption is not None)) \
        + int(bool(cfg.publish.get("facebook") and ig_caption is not None))
    status = "posted" if len(results) == wanted and wanted else ("partial" if results else "failed")
    ctx.tracker.update(post_id, status=status, error=" | ".join(errors) or None)


def _publish_for_approval(ctx: Ctx, post_id: int, video: Path, title: str, description: str,
                          tags: list[str], category: str, thumbnail: Path | None,
                          first_comment: str | None, kind: str) -> None:
    """Upload as UNLISTED and ask the owner on Telegram; it goes public only after 'approve vN'."""
    from autopilot import approvals
    cfg = ctx.cfg
    try:
        token = ctx.yt_token()
        if not token:
            raise RuntimeError("YouTube credentials not set")
        r = yt.upload(token, video, title, description, tags, category, "unlisted", cfg.safety.made_for_kids,
                      cfg.safety.disclose_synthetic_media,
                      "hi" if cfg.channel.language in ("hi", "hinglish") else "en")
        ctx.tracker.update(post_id, yt_id=r["id"], yt_url=r["url"], status="awaiting approval")
        if thumbnail and thumbnail.exists():
            yt.set_thumbnail(token, r["id"], thumbnail)
        if first_comment:
            yt.comment(token, r["id"], first_comment)
        series = (cfg.get("playlists") or {}).get(getattr(ctx, "_series", None) or "")
        if series:
            yt.add_to_playlist(token, series["title"], r["id"],
                               Path(cfg.paths.data_dir) / ("playlists-hindi.json" if cfg.platform == "hindi" else "playlists.json"),
                               series.get("description", ""))
        approvals.add(cfg.paths.data_dir, post_id, cfg.platform, r["id"], title, kind)
        chan = "Iron Agora Hindi" if cfg.platform == "hindi" else "The Iron Agora"
        msg = (f"🎬 Please review before it goes live ({chan}, {kind}):\n{title}\n{r['url']}\n\n"
               f"Reply  approve v{post_id}  to publish, or  reject v{post_id}  to keep it hidden.")
        tok = os.environ.get("YT_INBOX_BOT_TOKEN")
        if tok:
            from autopilot.inbox import Inbox
            Inbox(tok, cfg.paths.data_dir, name="youtube", label="youtube")._say(msg)
        log.info("APPROVAL requested: %s %s", title, r["url"])
    except Exception as e:  # noqa: BLE001
        ctx.tracker.update(post_id, status="failed", error=f"approval upload: {e}"[:900])
        log.error("approval upload failed: %s", e)


def cmd_approvals_watch(ctx: Ctx, minutes: int = 50) -> None:
    """Watch @IronAgoraYT_bot for ~50 min and apply approve/reject replies within ~30 seconds.
    Only data/approvals.json is written here (tracker status is synced by the main jobs)."""
    import time
    from autopilot import approvals
    from autopilot.inbox import Inbox
    tok = os.environ.get("YT_INBOX_BOT_TOKEN")
    if not tok:
        return
    bot = Inbox(tok, ctx.cfg.paths.data_dir, name="youtube", label="youtube")
    owner = bot.state.get("owner")
    d = ctx.cfg.paths.data_dir
    done_updates: set[int] = set()
    tokens: dict[str, str] = {}
    end = time.time() + minutes * 60
    while time.time() < end:
        for uid, pid, ok in approvals.peek_decisions(tok, owner):
            if uid in done_updates:
                continue
            done_updates.add(uid)
            items = approvals.load(d)
            hit = [i for i in items if i["post_id"] == pid and i["status"] == "waiting"]
            for it in hit:
                plat = it["platform"]
                if plat not in tokens:
                    tokens[plat] = Ctx(dry_run=False, platform=plat).yt_token() or ""
                if tokens[plat] and approvals.set_privacy(tokens[plat], it["yt_id"], "public" if ok else "private"):
                    it["status"] = "published" if ok else "rejected"
                    bot._say(f"✅ v{pid} is now PUBLIC: https://youtu.be/{it['yt_id']}" if ok
                             else f"🗑 v{pid} set to private — nobody can see it.")
                    log.info("approval applied: v%s -> %s", pid, it["status"])
            if hit:
                approvals.save(d, items)
        time.sleep(30)


def sync_approval_status(ctx: Ctx) -> None:
    """Main jobs: copy approval outcomes into the tracker."""
    from autopilot import approvals
    for it in approvals.load(ctx.cfg.paths.data_dir):
        if it["status"] in ("published", "rejected") and it.get("platform") == ctx.cfg.platform:
            ctx.tracker.update(it["post_id"], status="posted" if it["status"] == "published" else "rejected by owner")


def cmd_approvals(ctx: Ctx) -> None:
    """Apply the owner's Telegram decisions: approve -> public, reject -> private."""
    from autopilot import approvals
    d = ctx.cfg.paths.data_dir
    items = approvals.load(d)
    changed = False
    for it in items:
        if it["status"] not in ("approve", "reject"):
            continue
        c = Ctx(dry_run=False, platform=it["platform"])
        tok = c.yt_token()
        if not tok:
            continue
        ok = approvals.set_privacy(tok, it["yt_id"], "public" if it["status"] == "approve" else "private")
        if ok:
            it["status"] = "published" if it["status"] == "approve" else "rejected"
            c.tracker.update(it["post_id"], status="posted" if it["status"] == "published" else "rejected by owner")
            log.info("approval applied: v%s -> %s", it["post_id"], it["status"])
            changed = True
    if changed:
        approvals.save(d, items)


# ---- two-part series: one pair a day per engine (part 1 in its first slot, part 2 in the next) ----
def _series_path(cfg) -> Path:
    d = Path(cfg.paths.data_dir) / "series"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{cfg.platform}.json"


def _series_state(cfg) -> dict:
    try:
        return json.loads(_series_path(cfg).read_text())
    except Exception:  # noqa: BLE001
        return {}


def _today(cfg) -> str:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(cfg.channel.get("timezone", "Asia/Kolkata"))).date().isoformat()


def _series_due(cfg) -> bool:
    sc = cfg.get("series") or {}
    if not sc.get("enabled", False) or cfg.platform not in (sc.get("engines") or []):
        return False
    st = _series_state(cfg)
    return st.get("last_date") != _today(cfg) and not st.get("pending")


def _series_queue(cfg, part1: dict, part2: dict, post_id: int) -> None:
    _series_path(cfg).write_text(json.dumps({
        "last_date": _today(cfg), "pending": True, "part1_post": post_id,
        "part1_title": part1["title"], "part2": part2}, ensure_ascii=False, indent=1))


def _series_take(cfg) -> dict | None:
    st = _series_state(cfg)
    if not st.get("pending"):
        return None
    try:                                          # link part 1 wherever it went live
        row = Tracker(cfg.paths.data_dir).db.execute(
            "SELECT yt_url, ig_url, status FROM posts WHERE id=?", (st.get("part1_post"),)).fetchone()
        if not row or row["status"] not in ("posted", "partial"):
            log.info("series: part 1 did not go live — dropping its part 2")
            st["pending"] = False
            _series_path(cfg).write_text(json.dumps(st, ensure_ascii=False, indent=1))
            return None
        st["part1_url"] = row["yt_url"] or row["ig_url"] or ""
    except Exception:  # noqa: BLE001
        pass
    st["pending"] = False
    _series_path(cfg).write_text(json.dumps(st, ensure_ascii=False, indent=1))
    return st


def make_short(ctx: Ctx, todays_trends: list[dict], slot: int, preset: dict | None = None) -> None:
    cfg, tr = ctx.cfg, ctx.tracker
    n = tr.count("short")
    fmt = choose_format(cfg, tr, n)
    if preset:                         # re-make an existing script (e.g. after a bad voice take)
        fmt = next((f for f in cfg.formats if f["id"] == preset.get("format")), fmt)
    theme = _rotate(cfg.visuals.themes, n)
    provider = "tone" if ctx.demo else resolve_provider(cfg, ctx.keys["ELEVENLABS_API_KEY"],
                                                         ctx.keys["GEMINI_API_KEY"])
    voices = {"elevenlabs": cfg.voice.elevenlabs_voice_ids,
              "gemini": cfg.voice.gemini_voices}.get(provider) or cfg.voice.voices
    voice_name = _rotate(voices, n)
    post_id = tr.new_post(kind="short", format=fmt["id"], voice=voice_name, theme=theme["name"])
    try:
        if ctx.demo:
            script = writer.demo_script(fmt["id"])
        elif preset:
            script = preset
        else:
            winners = []
            if research.is_research_day(cfg, cfg.channel.get("timezone", "Asia/Kolkata")) \
                    or os.environ.get("FORCE_RESEARCH") == "1":
                winners = research.gather(ctx, cfg)
                if len(winners) > 3:             # rotate so each slot learns from different winners
                    k = (tr.count("short") * 3) % len(winners)
                    winners = winners[k:] + winners[:k]
                if winners:
                    log.info("research day: writing an original video inspired by %d winners", len(winners))
            posted = dedupe.load_posted(tr)              # every engine: they share one Instagram page
            done = list(dict.fromkeys([p["topic"] for p in posted] + tr.recent_topics()))
            queued = _series_take(cfg)
            if queued:                                   # part 2 of today's two-part story
                fmt = next((f for f in cfg.formats if f["id"] == queued["part2"].get("format")), fmt)
                script = queued["part2"]
                script["series_part1_url"] = queued.get("part1_url", "")
                log.info("series: posting part 2 of '%s'", queued.get("part1_title"))
            elif _series_due(cfg):
                script = writer.write_script(cfg, ctx.llm(), fmt, todays_trends, done,
                                             winners, extra=writer.SERIES_PART1, series_part=1,
                                             posted=posted)
                if "(Part 1)" not in script["title"]:
                    script["title"] = script["title"].strip() + " (Part 1)"
                try:
                    part2 = writer.write_part2(cfg, ctx.llm(), fmt, script)
                    _series_queue(cfg, script, part2, post_id)
                except Exception as e:  # noqa: BLE001
                    log.warning("series: part 2 failed (%s) — posting part 1 as a normal video", e)
                    script.pop("series_part", None)
            else:
                script = writer.write_script(cfg, ctx.llm(), fmt,
                                             todays_trends, done, winners, posted=posted)
        ctx._series = fmt["id"]
        tr.update(post_id, topic=script["topic"], trend_used=script.get("trend_used"),
                  title=script["title"], script_json=script)
        log.info("script: [%s] %s (%s)", fmt["id"], script["title"], "demo" if ctx.demo else ctx.llm().provider)

        if not ctx.demo:
            try:
                seo.optimize(cfg, ctx.llm(), script, todays_trends, cfg.platform)
            except Exception as e:  # noqa: BLE001
                log.warning("SEO step skipped: %s", e)
        bed = music.pick_bed(cfg, tr.recent_music(), script.get("music_mood", ""))
        stem = f"{cfg.platform}_{slot+1}_{post_id:04d}"
        video = ctx.out / f"{stem}.mp4"
        def _render(strict: bool) -> dict:
            return render.render_short(script, cfg, theme, provider, voice_name,
                                       ctx.out / f"_work_{stem}", video, bed,
                                       ctx.stock(),
                                       ctx.keys["ELEVENLABS_API_KEY"], ctx.keys["GEMINI_API_KEY"],
                                       ctx.logo(), strict=strict)
        try:
            meta = _render(preset is None)
        except render.TooLong as e:
            # narration too long for the cap: cut words in proportion and voice it again once
            words = writer._words(script)
            target = int(words * e.limit / e.seconds * 0.93)
            log.info("%s — cutting script %d → %d words and re-voicing", e, words, target)
            script = writer.enforce_length(ctx.llm(), script, target, cfg)
            tr.update(post_id, title=script["title"], script_json=script)
            meta = _render(False)
        tr.update(post_id, duration=meta["duration"], video_file=str(video),
                  music=bed["path"].name if bed else None, status="rendered")
        credits = music.attribution_block([bed] if bed else [])
        if meta["stock"]:
            src = sorted({c.get("source", "Pexels") for c in meta["stock"]})
            credits += "\nStock footage: " + ", ".join(src) + _photo_credits(meta["stock"])
        description = _compose_description(cfg, script, credits)
        ig_engage = " · ".join(cfg.channel.get("engagement_lines", []))
        cap = script["instagram_caption"].strip()
        if script.get("seo"):   # Instagram allows max 5 hashtags: replace any with the SEO five
            cap = seo.strip_hashtags(cap)
        ig_caption = (cap + ("\n\n" + ig_engage if ig_engage else "")
                      + (credits.replace("\n\n", "\n") if credits else ""))
        if script.get("seo"):
            ig_caption += "\n\n" + " ".join(script["seo"]["ig_hashtags"])
        (ctx.out / f"{stem}.json").write_text(json.dumps(
            {"script": script, "description": description, "ig_caption": ig_caption,
             "stock": meta["stock"], "transitions": meta["transitions"]},
            ensure_ascii=False, indent=2, default=str))
        title = script["title"]
        if "#shorts" not in title.lower() and len(title) <= 90:
            title = f"{title} #shorts"
        yt_tags = script["seo"]["yt_tags"] if script.get("seo") else script["tags"]
        _publish(ctx, post_id, video, title, description, yt_tags, ig_caption,
                 cfg.publish.youtube_category_id, first_comment=script.get("pinned_comment"))
        shutil.rmtree(ctx.out / f"_work_{stem}", ignore_errors=True)
    except Exception as e:  # noqa: BLE001
        tr.update(post_id, status="failed", error=str(e)[:900])
        log.error("short failed: %s\n%s", e, traceback.format_exc())


def make_mix(ctx: Ctx) -> None:
    cfg, tr = ctx.cfg, ctx.tracker
    tracks = music.mix_tracks(cfg)
    if not tracks:
        log.warning("music mix skipped: no licensed tracks in %s (see assets/music/README.md)",
                    cfg.music.library_dir)
        return
    minutes = int(cfg.schedule.long_music_mix_minutes)
    n = tr.count("mix")
    theme = _rotate(cfg.visuals.themes, n + 1)
    recent = [r["topic"] for r in tr.posts(200) if r["kind"] == "mix" and r["topic"]]
    try:
        llm = None if ctx.demo else ctx.llm()
    except RuntimeError:
        llm = None
    m = writer.mix_meta(cfg, llm, minutes, recent)
    post_id = tr.new_post(kind="mix", format="music_mix", topic=m["theme"] if "theme" in m else m["title"],
                          title=m["title"], theme=theme["name"])
    try:
        video = ctx.out / f"mix_{post_id:04d}.mp4"
        meta = render.render_long_mix(tracks, minutes, m["title"], m.get("subtitle", ""), cfg,
                                      theme, ctx.out / f"_work_mix_{post_id}", video,
                                      ctx.stock(),
                                      m["visual_query"], ctx.logo())
        tr.update(post_id, duration=meta["duration"], video_file=str(video), status="rendered")
        credits = music.attribution_block(meta["tracks_used"])
        desc = "\n".join([m.get("description", ""), "", "Tracklist:", *meta["tracklist"],
                          credits, "", " ".join(cfg.channel.hashtags[:3])]).strip()
        _publish(ctx, post_id, video, m["title"], desc, m.get("tags", []), None, "10",
                 meta["thumbnail"])
        # teaser short (YouTube Short + Reel) that points to the full mix
        teaser_id = tr.new_post(kind="short", format="mix_teaser", topic=f"teaser: {m['title']}",
                                title=f"{m['title'][:70]} #shorts", theme=theme["name"],
                                video_file=str(meta["teaser"]), duration=30)
        cap = f"{m['title']} — full mix on our YouTube channel 🎧{credits.replace(chr(10)*2, chr(10))}"
        _publish(ctx, teaser_id, meta["teaser"], f"{m['title'][:70]} #shorts",
                 desc, m.get("tags", []), cap, "10")
        shutil.rmtree(ctx.out / f"_work_mix_{post_id}", ignore_errors=True)
    except Exception as e:  # noqa: BLE001
        tr.update(post_id, status="failed", error=str(e)[:900])
        log.error("mix failed: %s\n%s", e, traceback.format_exc())


def _compiled_path(ctx: Ctx) -> Path:
    lang = "hi" if ctx.cfg.platform == "hindi" else "en"
    return Path(ctx.cfg.paths.data_dir) / f"compiled-{lang}.json"


def _mark_compiled(ctx: Ctx, ids: list[int]) -> None:
    p = _compiled_path(ctx)
    done = json.loads(p.read_text()) if p.exists() else []
    p.write_text(json.dumps(sorted(set(done) | set(ids))))


def _compilation_material(ctx: Ctx, n: int = 12) -> list[dict]:
    """This channel's most-viewed Shorts not yet used in a compilation (one per subject)."""
    from autopilot.dedupe import subject
    tr = ctx.tracker
    used = set(json.loads(_compiled_path(ctx).read_text())) if _compiled_path(ctx).exists() else set()
    plats = ["hindi"] if ctx.cfg.platform == "hindi" else ["english", "youtube", "instagram"]
    own = {f["id"] for f in ctx.cfg.formats}           # our own formats only (no partner/product reels)
    rows = [r for r in tr.db.execute(
        "SELECT id, topic, title, format, script_json FROM posts WHERE kind='short' "
        "AND status IN ('posted','partial') AND topic IS NOT NULL AND platform IN (%s)" % ",".join("?" * len(plats)),
        plats).fetchall() if r["format"] in own]
    latest = tr.latest_stats()
    cands = []
    for r in rows:
        if r["id"] in used:
            continue
        views = sum(int((latest.get((r["id"], p)) or {"views": 0})["views"] or 0) for p in ("youtube", "instagram"))
        try:
            sc = json.loads(r["script_json"] or "{}")
        except ValueError:
            sc = {}
        gist = " ".join(x.get("narration", "") for x in sc.get("scenes", []))
        cands.append({"id": r["id"], "topic": r["topic"], "title": r["title"], "views": views, "gist": gist})
    cands.sort(key=lambda c: c["views"], reverse=True)
    out, seen = [], []
    for c in cands:                                  # skip repeats of the same subject (e.g. 2 squid Shorts)
        subj = subject(c["topic"])
        if any(len(subj & s) / max(1, min(len(subj), len(s))) >= 0.5 for s in seen):
            continue
        seen.append(subj); out.append(c)
        if len(out) == n:
            break
    return out


def _photo_credits(stock: list[dict]) -> str:
    """Attribution for Wikimedia Commons photos (CC BY / BY-SA require it); NASA is public domain."""
    lines = [f"\nPhoto: {c.get('author') or 'Wikimedia Commons'} — {c.get('license', '')} — {c.get('page', '')}"
             for c in stock if c.get("source") == "Wikimedia Commons"]
    return "".join(dict.fromkeys(lines))[:1500]


def _safe_token(ctx: Ctx) -> str | None:
    try:
        return ctx.yt_token()
    except Exception:  # noqa: BLE001
        return None


def _long_series_path(ctx: Ctx) -> Path:
    return Path(ctx.cfg.paths.data_dir) / ("longseries-hi.json" if ctx.cfg.platform == "hindi" else "longseries-en.json")


def _long_series(ctx: Ctx) -> dict:
    """The suspense series in progress (next episode), or a fresh one once the last is finished."""
    total = int((ctx.cfg.get("long_video") or {}).get("series_episodes", 4))
    p = _long_series_path(ctx)
    st = json.loads(p.read_text()) if p.exists() else {}
    if not st or len(st.get("episodes", [])) >= st.get("total", total):
        if st:
            hist = p.with_name(p.stem + "-done.json")
            done = json.loads(hist.read_text()) if hist.exists() else []
            hist.write_text(json.dumps(done + [st], ensure_ascii=False, indent=1))
        st = {"total": total, "episodes": []}
    st["ep"] = len(st["episodes"]) + 1
    return st


def _save_long_series(ctx: Ctx, st: dict) -> None:
    st = {k: v for k, v in st.items() if k != "ep"}
    _long_series_path(ctx).write_text(json.dumps(st, ensure_ascii=False, indent=1))


def make_long(ctx: Ctx, todays_trends: list[dict], compilation: bool = False) -> None:
    """Weekly 8-10 minute landscape deep dive: builds watch hours for the Partner Program."""
    cfg, tr = ctx.cfg, ctx.tracker
    n = tr.count("long")
    theme = _rotate(cfg.visuals.themes, n + 2)
    provider = "tone" if ctx.demo else resolve_provider(cfg, ctx.keys["ELEVENLABS_API_KEY"],
                                                         ctx.keys["GEMINI_API_KEY"])
    voices = {"elevenlabs": cfg.voice.elevenlabs_voice_ids,
              "gemini": cfg.voice.gemini_voices}.get(provider) or cfg.voice.voices
    voice_name = voices[0]
    ctx._series = "deep_dive"
    ctx._kind = "long"
    post_id = tr.new_post(kind="long", format="deep_dive", voice=voice_name, theme=theme["name"])
    try:
        lv = cfg.get("long_video") or {}
        if compilation or ctx.today.strftime("%a") in (lv.get("series_weekdays") or []):
            st = _long_series(ctx)
            ctx._series = "suspense"
            script = writer.write_longform(cfg, ctx.llm(), [], tr.recent_topics(), series=st)
            st.setdefault("title", script.get("series_title") or script["title"].split("|")[0].strip())
            st.setdefault("premise", script.get("premise", ""))
            st["episodes"].append({"ep": st["ep"], "summary": script.get("episode_summary", ""), "post": post_id})
            if not ctx.dry:                      # a test render must not use up an episode
                _save_long_series(ctx, st)
            log.info("suspense series: '%s' episode %d/%d", st.get("title"), st["ep"], st["total"])
        else:
            from autopilot import proposals, scout
            cats = list(lv.get("categories") or writer.LONG_CATEGORIES)
            for k, d in proposals.approved_categories(cfg.paths.data_dir).items():   # owner-approved new topics
                writer.LONG_CATEGORIES[k] = d["brief"]
                scout.QUERIES.setdefault(k, d.get("queries", {}))
                if k not in cats:
                    cats.append(k)
            cat = cats[tr.count("long") % len(cats)]
            log.info("long-form category: %s", cat)
            script, last_err = None, None
            for k in range(5):        # topic keeps repeating (or no facts for games)? move to the next category
                try:
                    script = writer.write_longform(cfg, ctx.llm(), todays_trends, tr.recent_topics(), category=cat,
                                                   yt_token=_safe_token(ctx), posted=load_posted(tr))
                    break
                except RuntimeError as e:
                    last_err = e
                    log.warning("%s — trying the next category", e)
                    cat = cats[(cats.index(cat) + 1) % len(cats)]
                    log.info("long-form category: %s", cat)
            if script is None:
                raise last_err
            script["long_category"] = cat
        tr.update(post_id, topic=script["topic"], title=script["title"], script_json=script)
        log.info("long-form: %s (%d chapters)", script["title"], len(script["chapters"]))
        bed = music.pick_bed(cfg, tr.recent_music(), script.get("music_mood", ""))
        video = ctx.out / f"long_{post_id:04d}.mp4"
        meta = render.render_long_video(script, cfg, theme, provider, voice_name,
                                        ctx.out / f"_work_long_{post_id}", video, bed, ctx.stock(),
                                        ctx.keys["ELEVENLABS_API_KEY"], ctx.keys["GEMINI_API_KEY"],
                                        ctx.logo())
        tr.update(post_id, duration=meta["duration"], video_file=str(video),
                  music=bed["path"].name if bed else None, status="rendered")
        credits = music.attribution_block([bed] if bed else [])
        if meta["stock"]:
            credits += ("\nStock footage: " + ", ".join(sorted({c.get("source", "") for c in meta["stock"]}))
                        + _photo_credits(meta["stock"]))
        engage = "\n".join(cfg.channel.get("engagement_lines", []))
        desc = "\n".join([script["description"].strip(), "", "Chapters:", *meta["chapters"], "",
                          engage, "", cfg.channel.call_to_action,
                          " ".join(cfg.channel.hashtags[:3]), credits]).strip()
        (ctx.out / f"long_{post_id:04d}.json").write_text(json.dumps(
            {"script": script, "description": desc}, ensure_ascii=False, indent=2, default=str))
        _publish(ctx, post_id, video, script["title"], desc, script["tags"], None,
                 cfg.publish.youtube_category_id, meta["thumbnail"],
                 first_comment=script.get("pinned_comment"))
        shutil.rmtree(ctx.out / f"_work_long_{post_id}", ignore_errors=True)
    except Exception as e:  # noqa: BLE001
        tr.update(post_id, status="failed", error=str(e)[:900])
        log.error("long-form failed: %s\n%s", e, traceback.format_exc())


def cmd_check(ctx: Ctx) -> None:
    """Diagnose the Meta token without printing it: type, validity, scopes, linked Page/IG."""
    import requests
    for name in ("GEMINI_API_KEY", "GEMINI_API_KEY_2"):
        k = os.environ.get(name, "")
        if not k:
            log.info("CHECK %s: not set", name); continue
        r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-lite-latest:generateContent",
                          params={"key": k}, timeout=60,
                          json={"contents": [{"parts": [{"text": "Reply with the single word OK."}]}]})
        log.info("CHECK %s: HTTP %s %s", name, r.status_code, "" if r.status_code < 400 else r.text[:160])
    tok, v = ctx.keys["IG_ACCESS_TOKEN"], ctx.cfg.publish.graph_api_version
    if not tok:
        log.error("IG_ACCESS_TOKEN not set"); return
    g = f"https://graph.facebook.com/{v}"
    d = requests.get(f"{g}/debug_token", params={"input_token": tok, "access_token": tok}, timeout=30).json()
    data = d.get("data", d)
    log.info("CHECK token: type=%s valid=%s app=%s expires=%s profile=%s",
             data.get("type"), data.get("is_valid"), data.get("application"),
             data.get("expires_at"), data.get("profile_id"))
    log.info("CHECK scopes: %s", ",".join(data.get("scopes", [])))
    try:                                   # raw Facebook Reel metrics for the newest post
        fbp = FBPage(tok, ctx.keys["FB_PAGE_ID"], v)
        row = ctx.tracker.db.execute("SELECT fb_id FROM posts WHERE fb_id IS NOT NULL AND status!='removed' "
                                     "ORDER BY id DESC LIMIT 3").fetchall()
        for (vid,) in row:
            for metric in ("blue_reels_play_count", "fb_reels_total_plays", "fb_reels_replay_count",
                           "post_impressions_unique", "post_video_views"):
                r = requests.get(f"{g}/{vid}/video_insights", params={"metric": metric, "access_token": fbp.token}, timeout=30)
                log.info("CHECK fb %s %s: %s %s", vid, metric, r.status_code, r.text[:140])
            r = requests.get(f"{g}/{vid}", params={"fields": "views,length,status,permalink_url", "access_token": fbp.token}, timeout=30)
            log.info("CHECK fb %s fields: %s %s", vid, r.status_code, r.text[:200])
    except Exception as e:  # noqa: BLE001
        log.info("CHECK fb failed: %s", e)
    try:
        yr = requests.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "statistics", "mine": "true"},
                          headers={"Authorization": f"Bearer {ctx.yt_token()}"}, timeout=30).json()
        log.info("CHECK yt channel: %s", (yr.get("items") or [{}])[0].get("statistics"))
    except Exception as e:  # noqa: BLE001
        log.info("CHECK yt channel failed: %s", e)
    me = requests.get(f"{g}/me", params={"fields": "id,name", "access_token": tok}, timeout=30).json()
    log.info("CHECK /me: %s", me)
    if ctx.keys["IG_USER_ID"]:
        ig = requests.get(f"{g}/{ctx.keys['IG_USER_ID']}", params={"fields": "username,followers_count",
                          "access_token": tok}, timeout=30).json()
        log.info("CHECK IG user: %s", ig)


def poll_inbox(ctx: Ctx) -> None:
    bots = [(n, os.environ.get(v)) for n, v in (("instagram", "INBOX_BOT_TOKEN"), ("youtube", "YT_INBOX_BOT_TOKEN"))]
    for name, tok in bots:
        if tok:
            _poll_one(ctx, name, tok)


def _poll_one(ctx: Ctx, name: str, tok: str) -> None:
    try:
        from autopilot.inbox import Inbox
        from autopilot.instagram import IG
        igt, uid = ctx.keys["IG_ACCESS_TOKEN"], ctx.keys["IG_USER_ID"]
        page_tok = IG(uid, igt, ctx.cfg.publish.graph_api_version).token if igt and uid else None
        watched = sorted({h for p in ("instagram", "hindi")
                          for h in ((ctx.cfg.get("platforms") or {}).get(p, {}).get("research", {})
                                    .get("instagram_accounts") or [])})
        n = Inbox(tok, ctx.cfg.paths.data_dir, uid, page_tok, ctx.cfg.publish.graph_api_version,
                  ctx.keys["GEMINI_API_KEY"], name).poll(watched)
        log.info("inbox (%s bot): %d new reference(s)", name, n)
    except Exception as e:  # noqa: BLE001
        log.warning("inbox poll failed: %s", e)


def cmd_research(ctx: Ctx) -> None:
    """Gather and log this engine's competitor winners (no writing, no posting)."""
    for w in research.gather(ctx, ctx.cfg)[:10]:
        log.info("WINNER %s | %s views, %s likes, %s comments | %s | %s%s", w["platform"], w["views"],
                 w["likes"], w["comments"], w["creator"], w["title"][:90],
                 " | REFERENCE" if w.get("reference") else "")


def cmd_fix(ctx: Ctx, pid: int) -> None:
    """Take a bad post down (YouTube → private, Facebook Reel → deleted) and publish the same
    script again, freshly voiced and rendered, to those destinations only."""
    import requests
    cfg, tr = ctx.cfg, ctx.tracker
    row = tr.db.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    if not row:
        log.error("fix: post %s not found", pid); return
    redo = []
    if row["yt_id"] and ctx.yt_token():
        r = requests.put("https://www.googleapis.com/youtube/v3/videos", params={"part": "status"},
                         headers={"Authorization": f"Bearer {ctx.yt_token()}"}, timeout=30,
                         json={"id": row["yt_id"], "status": {"privacyStatus": "private",
                               "selfDeclaredMadeForKids": False}})
        log.info("fix: YouTube %s → private: %s %s", row["yt_id"], r.status_code, r.text[:120] if r.status_code >= 400 else "")
        if r.status_code < 400:
            redo.append("youtube")
    if row["fb_id"] and ctx.keys["IG_ACCESS_TOKEN"]:
        fb = FBPage(ctx.keys["IG_ACCESS_TOKEN"], ctx.keys["FB_PAGE_ID"], cfg.publish.graph_api_version)
        r = requests.delete(f"https://graph.facebook.com/{cfg.publish.graph_api_version}/{row['fb_id']}",
                            params={"access_token": fb.token}, timeout=30)
        log.info("fix: Facebook %s deleted: %s %s", row["fb_id"], r.status_code, r.text[:120])
        if r.status_code < 400:
            redo.append("facebook")
    tr.update(pid, status="removed", error=f"taken down {datetime.now():%Y-%m-%d %H:%M}: voice read notes aloud")
    if not redo or not row["script_json"]:
        return
    pub = cfg["publish"]
    for k in ("youtube", "instagram", "facebook"):
        pub[k] = k in redo
    preset = json.loads(row["script_json"])
    preset["format"] = row["format"]
    log.info("fix: re-making '%s' for %s", preset.get("title"), ", ".join(redo))
    make_short(ctx, [], 0, preset)


def plan_active(cfg) -> bool:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    pl = cfg.get("plan") or {}
    if not pl:
        return False
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    return pl["start"] <= today <= pl["end"]


def plan_due(cfg) -> str | None:
    """Engine whose slot is due now (slots up to 25 min ahead count, since GitHub starts
    scheduled runs late), or None when nothing is due / plan inactive."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    if not plan_active(cfg):
        return None
    pl = cfg["plan"]
    now = datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(minutes=25)
    due = [i for i, hm in enumerate(pl["slots"]) if now.strftime("%H:%M") >= hm]
    if not due:
        return None
    engines = list(pl["engines"])
    # an engine is "behind" if it has fewer posts today than its slots so far
    for i in sorted(due, reverse=True):             # newest slot first
        eng = engines[i % len(engines)]
        allowed = sum(1 for j in due if engines[j % len(engines)] == eng)
        tr = Tracker(load_config()["paths"]["data_dir"])
        tr.platform = eng
        # posts made before 06:00 IST (manual extras at night) don't use up a plan slot
        posted = sum(1 for _ in tr.db.execute(
            "SELECT created_at FROM posts WHERE kind='short' AND platform=? "
            "AND status IN ('posted','partial') AND date(created_at, '+330 minutes') = date('now', '+330 minutes') "
            "AND time(created_at, '+330 minutes') >= '06:00:00' "
            "AND COALESCE(script_json, '') NOT LIKE '%\"collab_partner\"%'", (eng,)))
        if posted < allowed:
            log.info("plan: slot %s → %s (%d/%d posted today)", pl["slots"][i], eng, posted, allowed)
            return eng
    log.info("plan: all due slots already posted")
    return None


def cmd_fill(ctx: Ctx) -> None:
    """Re-post for destinations that failed today: one fresh short, published ONLY to the
    platforms this engine missed today (so platforms that already got today's post don't get two)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    cfg, tr = ctx.cfg, ctx.tracker
    tz = ZoneInfo(cfg.channel.get("timezone", "Asia/Kolkata"))
    today = datetime.now(tz).date()
    scope, args = tr._scope()
    rows = [r for r in tr.db.execute("SELECT * FROM posts WHERE kind='short'" + scope, args)
            if datetime.fromisoformat(r["created_at"]).astimezone(tz).date() == today]
    pub = cfg["publish"]
    got = {"youtube": any(r["yt_url"] for r in rows), "instagram": any(r["ig_url"] for r in rows),
           "facebook": any(r["fb_url"] for r in rows)}
    missing = [k for k in ("youtube", "instagram", "facebook") if pub.get(k) and not got[k]]
    if not missing:
        log.info("fill: nothing missing today for %s", cfg.platform)
        return
    for k in ("youtube", "instagram", "facebook"):
        pub[k] = k in missing
    log.info("fill: posting a fresh short only to %s", ", ".join(missing))
    make_short(ctx, [], 0)


def cmd_daily(ctx: Ctx, force_mix: bool = False, shorts: int | None = None,
              force_long: bool = False) -> None:
    cfg = ctx.cfg
    if (shorts is None and plan_active(cfg) and os.environ.get("GITHUB_EVENT_NAME") == "schedule"
            and cfg.platform in ("youtube", "instagram", "hindi")):
        log.info("2-week posting plan is running — regular daily Shorts/Reels paused")
        shorts = 0                      # the Wednesday deep dive (long_video) still runs
    todays = []
    if not ctx.demo:
        token = None
        try:
            token = ctx.yt_token()
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube auth unavailable for trends: %s", e)
        todays = trends.collect(cfg.channel.region, token, ctx.keys["YOUTUBE_API_KEY"],
                                cfg.get("trend_sources"),
                                (ctx.keys["IG_USER_ID"], ctx.keys["IG_ACCESS_TOKEN"]),
                                cfg.get("trend_hashtags"))
        (ctx.out / f"trends_{cfg.platform}.json").write_text(json.dumps(todays, ensure_ascii=False, indent=2))
    count = cfg.schedule.shorts_per_day if shorts is None else shorts
    if shorts is None and not ctx.demo and not ctx.dry:
        done = ctx.tracker.posted_today("short", cfg.channel.get("timezone", "Asia/Kolkata"))
        if done >= count:
            log.info("%s engine already posted %d short(s) today — skipping", cfg.platform, done)
            count = 0
        else:
            count -= done
    for slot in range(count):
        make_short(ctx, todays, slot)
    lv = cfg.get("long_video") or {}
    if force_long or (lv.get("enabled") and ctx.today.strftime("%a") in (lv.get("weekdays") or [])):
        make_long(ctx, todays)
    mix_day = cfg.schedule.get("long_music_mix_weekday")
    if force_mix or (mix_day and ctx.today.strftime("%a") == mix_day):
        make_mix(ctx)


def cmd_collab_lookup(ctx: Ctx) -> None:
    """Size up candidate Collab partners (Business Discovery): followers, Reel activity, avg views.
    Writes data/collab/targets.json with pages of 5k-50k followers that posted Reels recently."""
    import requests as rq
    from datetime import timezone, timedelta
    cfg = ctx.cfg
    base = f"https://graph.facebook.com/{cfg.publish.graph_api_version}/{ctx.keys['IG_USER_ID']}"
    token = ctx.keys["IG_ACCESS_TOKEN"]
    names = json.loads((Path(cfg.paths.data_dir) / "collab" / "candidates.json").read_text())
    since = datetime.now(timezone.utc) - timedelta(days=21)
    out = []
    for u in names:
        r = rq.get(base, params={"fields": f"business_discovery.username({u}){{username,name,followers_count,"
                   "media_count,biography,media.limit(20){like_count,comments_count,view_count,"
                   "media_product_type,timestamp}}", "access_token": token}, timeout=30)
        if r.status_code >= 400:
            log.info("collab: @%s not readable (personal account?)", u)
            continue
        bd = r.json().get("business_discovery", {})
        media = bd.get("media", {}).get("data", [])
        reels = [m for m in media if m.get("media_product_type") == "REELS"]
        recent = [m for m in reels if datetime.fromisoformat(m["timestamp"].replace("+0000", "+00:00")) >= since]
        views = [int(m.get("view_count") or 0) for m in reels if m.get("view_count")]
        likes = [int(m.get("like_count") or 0) for m in reels]
        row = {"username": bd.get("username", u), "name": bd.get("name", ""), "followers": bd.get("followers_count", 0),
               "posts": bd.get("media_count", 0), "reels_last_21d": len(recent),
               "avg_views": int(sum(views) / len(views)) if views else None,
               "avg_likes": int(sum(likes) / len(likes)) if likes else 0, "bio": (bd.get("biography") or "")[:150]}
        log.info("COLLAB @%-28s %7s followers | %2d reels/21d | avg views %s | avg likes %s",
                 row["username"], row["followers"], row["reels_last_21d"], row["avg_views"], row["avg_likes"])
        out.append(row)
    fit = sorted([r for r in out if 5000 <= (r["followers"] or 0) <= 50000 and r["reels_last_21d"] >= 3],
                 key=lambda r: (r["avg_views"] or r["avg_likes"] * 20), reverse=True)
    (Path(cfg.paths.data_dir) / "collab" / "targets.json").write_text(
        json.dumps({"fit": fit, "all": out}, ensure_ascii=False, indent=1))
    log.info("collab: %d readable, %d fit (5k-50k followers, active)", len(out), len(fit))


def cmd_yt_reauth(ctx: Ctx, code: str, target: str = "main") -> None:
    """Exchange a YouTube sign-in code (redirect http://127.0.0.1:8765/) for a new refresh token and
    store it sealed in the repo; the token itself is never printed."""
    import requests as rq
    from autopilot.sealed import seal
    r = rq.post(yt.TOKEN_URL, data={"code": code.strip(), "client_id": ctx.keys["YT_CLIENT_ID"],
                                    "client_secret": ctx.keys["YT_CLIENT_SECRET"],
                                    "redirect_uri": "http://127.0.0.1:8765/",
                                    "grant_type": "authorization_code"}, timeout=30)
    if r.status_code >= 400:
        raise SystemExit(f"sign-in code rejected: {r.json().get('error')} {r.json().get('error_description', '')}")
    tok = r.json()
    if "refresh_token" not in tok:
        raise SystemExit("no refresh token returned (sign in again with the consent screen)")
    log.info("granted scopes: %s", tok.get("scope"))
    ch = rq.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "snippet", "mine": "true"},
                headers={"Authorization": f"Bearer {tok['access_token']}"}, timeout=30).json()
    title = ((ch.get("items") or [{}])[0].get("snippet") or {}).get("title")
    log.info("signed-in channel: %s", title)
    if not title:
        raise SystemExit("this Google account has no YouTube channel — sign in with the Iron Agora one")
    if target == "hindi" and "hindi" not in title.lower():
        raise SystemExit(f"signed in as '{title}', not the Iron Agora Hindi channel — nothing stored")
    fname = "yt_refresh_hindi.sealed" if target == "hindi" else "yt_refresh.sealed"
    (Path(ctx.cfg.paths.data_dir) / fname).write_text(
        seal(tok["refresh_token"], ctx.keys["YT_CLIENT_SECRET"]))
    log.info("renewed YouTube sign-in stored (sealed)")


def cmd_yt_report(ctx: Ctx) -> None:
    """Channel diagnosis from YouTube Analytics: traffic sources, subscriber sources, per-video conversion."""
    import requests as rq
    from datetime import date, timedelta
    tok = ctx.yt_token()
    h = {"Authorization": f"Bearer {tok}"}
    start, end = (date.today() - timedelta(days=30)).isoformat(), date.today().isoformat()
    def q(**p):
        p.update({"ids": "channel==MINE", "startDate": start, "endDate": end})
        r = rq.get("https://youtubeanalytics.googleapis.com/v2/reports", params=p, headers=h, timeout=30)
        if r.status_code >= 400:
            log.warning("YTREPORT query failed %s: %s", p.get("dimensions"), r.text[:200]); return []
        j = r.json(); cols = [c["name"] for c in j.get("columnHeaders", [])]
        return [dict(zip(cols, row)) for row in j.get("rows", [])]
    for row in q(metrics="views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,subscribersGained,subscribersLost,likes,comments,shares"):
        log.info("YTREPORT totals: %s", row)
    for row in q(dimensions="insightTrafficSourceType", metrics="views,estimatedMinutesWatched", sort="-views"):
        log.info("YTREPORT traffic: %s", row)
    for row in q(dimensions="creatorContentType", metrics="views,averageViewPercentage,subscribersGained"):
        log.info("YTREPORT content type: %s", row)
    for row in q(dimensions="country", metrics="views,subscribersGained", sort="-views", maxResults=8):
        log.info("YTREPORT country: %s", row)
    for row in q(dimensions="video", metrics="views,averageViewPercentage,subscribersGained,likes,shares,comments",
                 sort="-subscribersGained", maxResults=15):
        t = ctx.tracker.db.execute("SELECT title, platform FROM posts WHERE yt_id=?", (row["video"],)).fetchone()
        log.info("YTREPORT video: %s | %s | %s", t["title"] if t else row["video"], t["platform"] if t else "", row)
    for row in q(dimensions="insightTrafficSourceDetail", filters="insightTrafficSourceType==YT_SEARCH",
                 metrics="views", sort="-views", maxResults=15):
        log.info("YTREPORT search term: %s", row)


CHANNEL_SEO = {
    "english": {
        "description": (
            "Mind-blowing science, nature and engineering facts in under 35 seconds. 🌍🔬\n\n"
            "Every day: the weirdest animals, how giant machines work, space mysteries and everyday "
            "things with crazy science behind them, explained fast and accurately.\n\n"
            "New Shorts every day, plus 2-part stories. Subscribe so you never miss Part 2.\n\n"
            "Topics: science facts, animal facts, space facts, engineering explained, how things work, "
            "nature documentary shorts, amazing facts, did you know."),
        "keywords": ('"science facts" "amazing facts" "animal facts" "space facts" "how things work" '
                     '"engineering explained" "nature facts" "science shorts" "fun facts" "iron agora"'),
    },
    "hindi": {
        "description": (
            "Roz ke shocking facts, Hindi mein, 35 second se kam mein! 🤯\n\n"
            "Science, nature, engineering aur roz ki cheezon ke peeche ka asli raaz: makhana kaise "
            "banta hai, samandar ke neeche tunnel kaise banti hai, jaanwaron ke ajeeb facts aur bahut kuch.\n\n"
            "Roz naye Shorts + 2-part kahaniyan. Subscribe karo taaki Part 2 miss na ho!\n\n"
            "Topics: rochak tathya, amazing facts in hindi, science facts hindi, kaise banta hai, "
            "kaise kaam karta hai, gyan ki baatein, hindi facts shorts."),
        "keywords": ('"facts in hindi" "rochak tathya" "amazing facts hindi" "science facts hindi" '
                     '"kaise banta hai" "kaise kaam karta hai" "hindi facts" "gyan" "iron agora hindi"'),
    },
}


def cmd_yt_channel_seo(ctx: Ctx, which: str) -> None:
    """Rewrite the channel's description and keywords (brandingSettings) for search."""
    import requests as rq
    tok = ctx.yt_token()
    h = {"Authorization": f"Bearer {tok}"}
    ch = rq.get("https://www.googleapis.com/youtube/v3/channels", params={"part": "brandingSettings,snippet", "mine": "true"},
                headers=h, timeout=30).json()["items"][0]
    bs = ch.get("brandingSettings", {})
    bs.setdefault("channel", {})
    bs["channel"]["description"] = CHANNEL_SEO[which]["description"]
    bs["channel"]["keywords"] = CHANNEL_SEO[which]["keywords"]
    bs["channel"]["defaultLanguage"] = "hi" if which == "hindi" else "en"
    r = rq.put("https://www.googleapis.com/youtube/v3/channels", params={"part": "brandingSettings"},
               headers={**h, "Content-Type": "application/json"},
               json={"id": ch["id"], "brandingSettings": {"channel": bs["channel"], **({"image": bs["image"]} if "image" in bs else {})}},
               timeout=30)
    log.info("channel SEO (%s) on '%s': %s %s", which, ch["snippet"]["title"], r.status_code, r.text[:200] if r.status_code >= 400 else "ok")


COLLAB_STYLE = (
    "\n\nCOLLAB REEL (mandatory topic and style): {topic}\n"
    "This Reel is made for a Collab with the Hindi page @{user} (style: science & animal facts that "
    "sound fake but are true; weird creatures; human body). Make it a single 'jhooth lagta hai, par sach "
    "hai' fact with a jaw-dropping, TRUE payoff, very visual animal footage, no violence or gore. "
    "No series/Part labels. Do not mention any page or account names in the narration.\n"
    "EVERY scene's visual_query must name the same animal/subject (e.g. 'axolotl close up underwater', "
    "'axolotl leg regrowing illustration') so all footage shows THIS creature and nothing else. "
    "Every scene is a complete sentence (never end a scene with '...'). The second-last scene is an "
    "either/or question viewers answer in the comments. hook_text must be spelled correctly.\n")


def cmd_collab(ctx: Ctx, arg: str, post: bool) -> None:
    """collab-draft:<user>:<topic> renders a draft (saved for approval);
    collab-post:<user> publishes that exact draft with @user invited as Collab partner."""
    d = Path(ctx.cfg.paths.data_dir) / "collab"
    if post:
        user = arg.strip().lstrip("@")
        script = json.loads((d / f"draft-{user}.json").read_text())
        ctx.collab_override = [user]
        script["collab_partner"] = user          # marks it as an extra: doesn't use a plan slot
        log.info("collab: posting '%s' with @%s as Collab partner", script["title"], user)
        make_short(ctx, [], 0, preset=script)
        return
    user, topic = arg.split(":", 1)
    user = user.strip().lstrip("@")
    fmt = next((f for f in ctx.cfg.formats if "kahani" in f["id"] or "fact" in f["id"]), ctx.cfg.formats[0])
    subject = topic.split("-")[0].split("(")[0].strip().lower().split()[0]
    for attempt in range(4):
        script = writer.write_script(ctx.cfg, ctx.llm(), fmt, [], ctx.tracker.recent_topics(), None,
                                     extra=COLLAB_STYLE.format(topic=topic, user=user))
        script.pop("series_part", None)
        problems = []
        try:
            writer._check_part(script)
        except ValueError as e:
            problems.append(str(e))
        if not any("?" in x["narration"] for x in script["scenes"][-3:]):
            problems.append("no question for the comments")
        off = [x["visual_query"] for x in script["scenes"] if subject not in x.get("visual_query", "").lower()]
        if off:
            for x in script["scenes"]:                    # force every shot onto the subject
                if subject not in x.get("visual_query", "").lower():
                    x["visual_query"] = f"{subject} " + x.get("visual_query", "")
        if not problems:
            break
        log.warning("collab draft attempt %d rejected: %s", attempt + 1, "; ".join(problems))
    (d / f"draft-{user}.json").write_text(json.dumps(script, ensure_ascii=False, indent=1))
    log.info("collab draft for @%s: %s", user, script["title"])
    make_short(ctx, [], 0, preset=script)


def cmd_cinematic_demo(ctx: Ctx) -> None:
    """10-second sample of the long-video look (not posted)."""
    script = {"topic": "cinematic demo", "visual_topic": "foggy forest night", "title": "Cinematic demo",
              "thumbnail_text": "RAAT KE 2 BAJE", "description": "demo", "tags": [], "music_mood": "mysterious",
              "chapters": [{"title": "Raat ke 2 baje", "scenes": [
                  {"narration": "Raat ke theek do baje, jungle ki sadak par ek gaadi ruk gayi.",
                   "visual_query": "car headlights night road fog", "alt_query": "night road"},
                  {"narration": "Engine band tha, phir bhi headlights jal rahi thi.",
                   "visual_query": "dark forest fog night", "alt_query": "foggy trees"},
                  {"narration": "Aur driver seat... khaali thi.",
                   "visual_query": "empty car interior night", "alt_query": "car interior dark"}]}]}
    ctx.cfg.setdefault("long_video", {})["minutes"] = 1
    provider = resolve_provider(ctx.cfg, ctx.keys["ELEVENLABS_API_KEY"], ctx.keys["GEMINI_API_KEY"])
    voices = {"elevenlabs": ctx.cfg.voice.elevenlabs_voice_ids, "gemini": ctx.cfg.voice.gemini_voices}.get(provider) or ctx.cfg.voice.voices
    theme = _rotate(ctx.cfg.visuals.themes, 3)
    bed = music.pick_bed(ctx.cfg, [], "mysterious")
    video = ctx.out / "cinematic_demo.mp4"
    meta = render.render_long_video(script, ctx.cfg, theme, provider, voices[0], ctx.out / "_work_demo", video, bed,
                                    ctx.stock(), ctx.keys["ELEVENLABS_API_KEY"], ctx.keys["GEMINI_API_KEY"], ctx.logo())
    log.info("cinematic demo rendered: %.1fs", meta["duration"])


def cmd_weekly_insights() -> None:
    """Sunday: audience analysis for both languages, trend scan + skill review → proposals on Telegram."""
    from autopilot import audience, proposals
    from autopilot.inbox import Inbox
    for eng, lang in (("hindi", "hi"), ("english", "en")):
        try:
            audience.analyse(Ctx(dry_run=True, platform=eng), lang)
        except Exception as e:  # noqa: BLE001
            log.warning("audience analysis (%s) failed: %s", lang, e)
    ctx = Ctx(dry_run=True, platform="english")
    tok = os.environ.get("YT_INBOX_BOT_TOKEN")
    bot = Inbox(tok, ctx.cfg.paths.data_dir, label="youtube") if tok else None
    proposals.weekly(ctx, (lambda m: bot._say(m)) if bot else (lambda m: log.info("PROPOSALS\n%s", m)))


VISUAL_REF = """Watch this video and analyse ONLY its VISUALS (ignore the story and audio). Return JSON:
{"art_style": "exact style: 2D/3D, illustrated/realistic, line work, shading, colour palette",
 "how_made": "how the frames are most likely produced (AI images, hand-drawn, stock, 3D) and how they are animated",
 "motion": ["every camera/element motion technique used: zoom, pan, parallax layers, character puppet moves, lip/eye blinks, shakes, etc."],
 "effects": ["overlays and effects: fog, rain, flicker, grain, glow, vignette, particles, colour shifts"],
 "shot_pace": "average seconds per shot and how it changes in tense moments",
 "composition": "framing, close-ups vs wide, how characters/faces are shown",
 "text_on_screen": "titles/captions style if any",
 "consistency": "how characters stay consistent across shots",
 "recipe": ["step-by-step recipe to reproduce this look for free with open-source tools and ffmpeg"]}"""


FULL_REF = """Watch this whole YouTube video and break down WHY it gets huge views. Return JSON:
{"summary": "what the video is, 2 sentences",
 "first_10_seconds": "exact words/visuals of the opening and why they hook",
 "hooks": ["every re-hook / open loop / cliffhanger with its timestamp"],
 "story_structure": ["beats with timestamps"],
 "visual_style": "how it looks: footage type, animation, editing, effects, captions, pace (seconds per shot)",
 "audio": "voice style, music, sound effects",
 "retention_tricks": ["specific techniques that keep viewers to the end"],
 "title_thumbnail": "why the title/thumbnail make people click",
 "what_we_can_copy_free": ["concrete things a faceless channel can reproduce with free tools"],
 "what_we_cannot": ["things we can't copy and why"]}"""


def cmd_ref_breakdown(ctx: Ctx, url: str) -> None:
    import re as _re
    import requests as _rq
    from autopilot.intel import _gemini
    vid = (_re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url) or [None, ""])[1]
    tok = _safe_token(ctx)
    if tok and vid:
        H = {"Authorization": f"Bearer {tok}"}
        v = _rq.get("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=30,
                    params={"part": "snippet,statistics,contentDetails", "id": vid}).json().get("items", [{}])[0]
        sn = v.get("snippet", {})
        ch = _rq.get("https://www.googleapis.com/youtube/v3/channels", headers=H, timeout=30,
                     params={"part": "snippet,statistics", "id": sn.get("channelId", "")}).json().get("items", [{}])[0]
        log.info("REFSTATS %s", json.dumps({"title": sn.get("title"), "published": sn.get("publishedAt"),
                 "duration": v.get("contentDetails", {}).get("duration"), "stats": v.get("statistics"),
                 "channel": ch.get("snippet", {}).get("title"), "channel_created": ch.get("snippet", {}).get("publishedAt"),
                 "channel_stats": ch.get("statistics"), "tags": sn.get("tags", [])[:15],
                 "description": (sn.get("description") or "")[:600]}, ensure_ascii=False))
        vids = _rq.get("https://www.googleapis.com/youtube/v3/search", headers=H, timeout=30,
                       params={"part": "snippet", "channelId": sn.get("channelId", ""), "order": "viewCount",
                               "type": "video", "maxResults": 10}).json().get("items", [])
        ids = ",".join(x["id"]["videoId"] for x in vids if x.get("id", {}).get("videoId"))
        top = _rq.get("https://www.googleapis.com/youtube/v3/videos", headers=H, timeout=30,
                      params={"part": "snippet,statistics,contentDetails", "id": ids}).json().get("items", []) if ids else []
        log.info("REFTOP %s", json.dumps([{"t": t["snippet"]["title"], "views": t["statistics"].get("viewCount"),
                 "dur": t["contentDetails"]["duration"], "at": t["snippet"]["publishedAt"][:10]} for t in top], ensure_ascii=False))
    models = [ctx.cfg.llm.get("gemini_model", "gemini-flash-latest")] + list(ctx.cfg.llm.get("gemini_fallback_models") or [])
    data = None
    for key in [ctx.keys["GEMINI_API_KEY"], os.environ.get("GEMINI_API_KEY_2", "")]:
        if key:
            data = _gemini(key, models, [{"fileData": {"fileUri": url, "mimeType": "video/*"}}, {"text": FULL_REF}], 8000)
            if data:
                break
    p = Path(ctx.cfg.paths.data_dir) / "research" / "video-references.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"url": url, "analysis": data}, ensure_ascii=False) + "\n")
    log.info("REFBREAKDOWN %s", json.dumps(data, ensure_ascii=False))


def cmd_visual_ref(ctx: Ctx, url: str) -> None:
    from autopilot.intel import _gemini
    models = [ctx.cfg.llm.get("gemini_model", "gemini-flash-latest")] + list(ctx.cfg.llm.get("gemini_fallback_models") or [])
    data = None
    for key in [ctx.keys["GEMINI_API_KEY"], os.environ.get("GEMINI_API_KEY_2", "")]:
        if key:
            data = _gemini(key, models, [{"fileData": {"fileUri": url, "mimeType": "video/*"}}, {"text": VISUAL_REF}], 6000)
            if data:
                break
    if not data:
        raise SystemExit("could not analyse the reference video")
    p = Path(ctx.cfg.paths.data_dir) / "research" / "visual-references.jsonl"
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps({"url": url, "analysis": data}, ensure_ascii=False) + "\n")
    log.info("VISUALREF %s", json.dumps(data, ensure_ascii=False))


def cmd_illustrated_demo(ctx: Ctx) -> None:
    """10-second sample of the animated-illustration look (free open-source images), not posted."""
    import subprocess
    import sys
    work = ctx.out / "_illus"
    prompts = ["an old car stopped on a foggy forest road at night, headlights on, tall dark trees",
               "dense dark forest at night, thick fog, a faint silhouette between the trees",
               "inside an empty old car at night, driver seat empty, headlights glowing through fog"]
    if not os.environ.get("ILLUSTRATE_ENGINE") == "gemini":
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "torch", "--index-url",
                        "https://download.pytorch.org/whl/cpu"], check=False)
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "diffusers", "transformers", "accelerate"], check=False)
    subprocess.run([sys.executable, "tools/illustrate.py", str(work), *prompts], check=False)
    lines = ["Raat ke theek do baje, jungle ki sadak par ek gaadi ruk gayi.",
             "Engine band tha, phir bhi headlights jal rahi thi.",
             "Aur driver seat... khaali thi."]
    fxs = [["fog", "flicker"], ["fog"], ["fog", "flicker", "shake"]]
    scenes = [{"narration": t, "visual_query": "night forest", "image_path": str(work / f"key_{i:02d}.png"), "fx": f}
              for i, (t, f) in enumerate(zip(lines, fxs))]
    script = {"topic": "illustrated demo", "visual_topic": "night forest", "title": "Illustrated demo",
              "thumbnail_text": "RAAT KE 2 BAJE", "description": "demo", "tags": [], "music_mood": "mysterious",
              "chapters": [{"title": "Raat ke 2 baje", "scenes": scenes}]}
    provider = resolve_provider(ctx.cfg, ctx.keys["ELEVENLABS_API_KEY"], ctx.keys["GEMINI_API_KEY"])
    voices = {"elevenlabs": ctx.cfg.voice.elevenlabs_voice_ids, "gemini": ctx.cfg.voice.gemini_voices}.get(provider) or ctx.cfg.voice.voices
    bed = music.pick_bed(ctx.cfg, [], "mysterious")
    video = ctx.out / "illustrated_demo.mp4"
    meta = render.render_long_video(script, ctx.cfg, _rotate(ctx.cfg.visuals.themes, 3), provider, voices[0],
                                    ctx.out / "_work_illus", video, bed, ctx.stock(),
                                    ctx.keys["ELEVENLABS_API_KEY"], ctx.keys["GEMINI_API_KEY"], ctx.logo())
    for k in sorted(work.glob("key_*.png")):
        shutil.copy(k, ctx.out / f"illustrated_{k.name}")
    log.info("illustrated demo rendered: %.1fs", meta["duration"])


def cmd_talking_demo(ctx: Ctx, engine: str = "sadtalker") -> None:
    """Demo: talking close-ups (face + lip/eye/head movement) on a free Kaggle GPU, English and Hindi,
    each as 16:9 (long YouTube videos) and 9:16 (Reels and Shorts), logo top right. Never posts."""
    import base64
    import json as _json
    from autopilot import kaggle_gpu
    from autopilot.voice import _gemini_tts
    from autopilot.media import ffmpeg
    items = [
        {"name": "en", "voice": "Charon",
         "line": "I looked in the mirror. The back seat was empty. But someone behind me was still breathing.",
         "caption": "The back seat was empty... but someone was still breathing.",
         "style": "Speak like a scared man telling a true horror story, low and tense, in an American accent.",
         "prompt": ("cinematic close-up photo of a scared man in his 30s, front facing, looking at camera, "
                    "night, dim car interior light, sweat, shallow depth of field, film still, realistic skin"),
         "seed": 11},
        {"name": "hi", "voice": "Charon",
         "line": "Maine peeche mudke dekha... driver seat khaali thi. Phir bhi gaadi chal rahi thi.",
         "caption": "Driver seat khaali thi... phir bhi gaadi chal rahi thi.",
         "style": "Speak like a scared man telling a true horror story in Hindi, low and tense.",
         "prompt": ("cinematic close-up photo of a scared Indian man in his 30s, front facing, looking at camera, "
                    "night, dim car interior light, sweat, shallow depth of field, film still, realistic skin"),
         "seed": 7},
    ]
    work = ctx.out / "_talk"
    work.mkdir(parents=True, exist_ok=True)
    payload = []
    for it in items:
        raw = work / f"{it['name']}.wav"
        _gemini_tts(it["line"], it["voice"], it["style"], ctx.keys["GEMINI_API_KEY"], list(ctx.cfg.voice.gemini_models), raw)
        wav = work / f"{it['name']}16.wav"
        ffmpeg("-i", str(raw), "-ar", "16000", "-ac", "1", str(wav))
        it["raw"] = raw
        payload.append({"name": it["name"], "prompt": it["prompt"], "seed": it["seed"],
                        "audio_b64": base64.b64encode(wav.read_bytes()).decode()})
    echo = engine == "echomimic"
    script, slug, tag = (("tools/kaggle_echo.py", "iron-agora-echo", "talking_echo") if echo
                         else ("tools/kaggle_talk.py", "iron-agora-talk", "talking"))
    code = Path(script).read_text().replace(
        "__ITEMS_B64__", base64.b64encode(_json.dumps(payload).encode()).decode())
    files = {f.name: f for f in kaggle_gpu.run_gpu_script(code, slug, ctx.out)}
    logo = ctx.logo()
    font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    grade = "colorbalance=rs=-0.06:bs=0.08:rh=0.06:bh=-0.04,eq=contrast=1.08:saturation=0.85,noise=alls=6:allf=t,vignette=PI/5"
    for it in items:
        talk = files[f"talk_{it['name']}.mp4"]
        # 16:9 cinematic (long YouTube videos): letterboxed, logo top right
        w, h = 1920, 1080
        bar = int((h - w / 2.39) / 2)
        fill = ("[0:v]split[a][b];[a]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
                "boxblur=30:2,eq=brightness=-0.18[bg];[b]scale=-2:" + str(h - 2 * bar) + "[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,")
        fc = ((fill + grade + "," if echo else f"[0:v]scale=-2:{h - 2 * bar},pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,{grade},") +
              f"drawbox=0:0:{w}:{bar}:black:t=fill,drawbox=0:{h - bar}:{w}:{bar}:black:t=fill[v];"
              f"[2:v]scale=150:-1[lg];[v][lg]overlay=W-w-36:{bar + 24}[o]")
        ffmpeg("-i", str(talk), "-i", str(it["raw"]), "-i", str(logo), "-filter_complex", fc, "-map", "[o]", "-map", "1:a",
               "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
               str(ctx.out / f"{tag}_{it['name']}_16x9.mp4"))
        # 9:16 (Instagram Reels, YouTube Shorts): face over a blurred copy, caption, logo top right
        import textwrap
        capf = work / f"cap_{it['name']}.txt"
        capf.write_text("\n".join(textwrap.wrap(it["caption"], 26)))
        fc = ("[0:v]split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:2,"
              "eq=brightness=-0.15[bg];[b]scale=1000:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2-80," + grade + ","
              f"drawtext=fontfile={font}:textfile={capf}:fontcolor=white:fontsize=58:borderw=5:bordercolor=black:"
              "x=(w-text_w)/2:y=h-420:line_spacing=10[v];"
              "[2:v]scale=170:-1[lg];[v][lg]overlay=W-w-40:60[o]")
        ffmpeg("-i", str(talk), "-i", str(it["raw"]), "-i", str(logo), "-filter_complex", fc, "-map", "[o]", "-map", "1:a",
               "-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
               str(ctx.out / f"{tag}_{it['name']}_9x16.mp4"))
        if f"face_{it['name']}.png" in files:
            shutil.copy(files[f"face_{it['name']}.png"], ctx.out / f"{tag}_face_{it['name']}.png")
    log.info("talking demo rendered: %s", sorted(p.name for p in ctx.out.glob("talking_*.mp4")))


def cmd_retention() -> None:
    """Watch-time learning for each posting engine (its own file, read by its writer)."""
    from autopilot import retention
    for eng in ("hindi", "english"):
        try:
            retention.collect(Ctx(dry_run=True, platform=eng))
        except Exception as e:  # noqa: BLE001
            log.warning("retention collection failed for %s: %s", eng, e)


def cmd_stats(ctx: Ctx) -> None:
    posts = [p for p in ctx.tracker.posts(500) if p["yt_id"] or p["ig_id"]]
    yt_ids = {p["yt_id"]: p["id"] for p in posts if p["yt_id"]}
    if yt_ids:
        try:
            token = ctx.yt_token()
            if token:
                for vid, s in yt.stats(token, list(yt_ids)).items():
                    ctx.tracker.add_stats(yt_ids[vid], "youtube", s["views"], s["likes"],
                                          s["comments"], {"privacy": s["privacy"]})
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube stats failed: %s", e)
    ig = ctx.ig()
    if ig:
        for p in posts:
            if p["ig_id"]:
                s = ig.insights(p["ig_id"])
                if s:
                    ctx.tracker.add_stats(p["id"], "instagram", s.get("views", 0),
                                          s.get("likes", 0), s.get("comments", 0), s)
    if ctx.keys["IG_ACCESS_TOKEN"]:
        try:
            fb = FBPage(ctx.keys["IG_ACCESS_TOKEN"], ctx.keys["FB_PAGE_ID"], ctx.cfg.publish.graph_api_version)
            for p in ctx.tracker.posts(500):
                if "fb_id" in p.keys() and p["fb_id"] and p["status"] != "removed":
                    s = fb.video_stats(p["fb_id"])
                    if s:
                        ctx.tracker.add_stats(p["id"], "facebook", s.get("blue_reels_play_count", 0),
                                              s.get("post_video_likes_by_reaction_type", 0), 0, s)
        except Exception as e:  # noqa: BLE001
            log.warning("Facebook stats failed: %s", e)
    log.info("stats refreshed for %d posts", len(posts))


def cmd_dashboard(ctx: Ctx) -> None:
    d = Path(ctx.cfg.paths.data_dir)
    dashboard.build(ctx.tracker, d / "dashboard.html", ctx.cfg.channel.name)
    ctx.tracker.export_csv(d / "tracker.csv")
    log.info("dashboard → %s", d / "dashboard.html")


def cmd_ready(ctx: Ctx, folder: Path, rid: str, approved_sha: str) -> int:
    """Post one finished, approved video. Returns a process exit code."""
    from autopilot import ready
    cfg, tr = ctx.cfg, ctx.tracker
    try:
        video, post, facts = ready.load(folder, rid, approved_sha)
        chosen = ready.wanted(post)
    except Exception as e:  # noqa: BLE001
        log.error("ready: %s not posted: %s", rid, e)
        return 1
    key = f"ready/{rid}"
    row = tr.db.execute("SELECT * FROM posts WHERE video_file=?", (key,)).fetchone()
    pub = cfg["publish"]
    todo = [k for k in ready.missing(row) if pub.get(k) and k in chosen]
    log.info("ready: %s %.1fs %dx%d -> %s", rid, facts["seconds"], facts["w"], facts["h"],
             ", ".join(todo) or "nothing left to post")
    if not todo:
        return 0
    if ctx.dry:                            # prove the logins work; publish and record nothing
        ok = bool(ctx.yt_token())
        ig = ctx.ig()
        log.info("ready dry run: YouTube login %s", "OK" if ok else "MISSING")
        log.info("ready dry run: Instagram quota %s", ig.publish_limit() if ig else "login MISSING")
        fb = FBPage(ctx.keys["IG_ACCESS_TOKEN"], ctx.keys["FB_PAGE_ID"], cfg.publish.graph_api_version) \
            if ctx.keys["IG_ACCESS_TOKEN"] else None
        log.info("ready dry run: Facebook page %s", "OK" if fb and fb.page_id else "login MISSING")
        return 0 if ok and ig and fb else 1
    for k in ("youtube", "instagram", "facebook"):
        pub[k] = k in todo
    pid = row["id"] if row else tr.new_post(
        kind="short", format=post.get("format") or "premium_reel", topic=post["topic"], title=post["title"],
        duration=facts["seconds"], video_file=key, voice="external",
        script_json=json.dumps(post, ensure_ascii=False))
    ctx._series = post.get("series")
    _publish(ctx, pid, video, post["title"], post["description"], post.get("tags") or [],
             post["ig_caption"], str(post.get("category") or cfg.publish.youtube_category_id),
             first_comment=post.get("first_comment"))
    done = tr.db.execute("SELECT status, error FROM posts WHERE id=?", (pid,)).fetchone()
    log.info("ready: %s %s %s", rid, done["status"], done["error"] or "")
    return 0 if done["status"] == "posted" else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", help="daily | demo | mix | long | stats | dashboard | check | fill | "
                                     "research | inspired | ready | fix-<post id>")
    ap.add_argument("--dry-run", action="store_true", help="render but do not post")
    ap.add_argument("--shorts", type=int, help="override shorts_per_day for this run")
    ap.add_argument("--platform", choices=["youtube", "instagram", "hindi", "english", "both"],
                    help="run one engine on its own (own trends, style, length, posting)")
    ap.add_argument("--ready-dir", default="ready", help="folder with video.mp4 + post.json (ready)")
    ap.add_argument("--ready-id", default="", help="name of the finished video (ready)")
    ap.add_argument("--ready-sha", default="", help="first 12+ characters of the approved video's SHA-256")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.command == "ready":               # finished video, approved by the owner
        ctx = Ctx(dry_run=a.dry_run, platform=a.platform or "hindi")
        code = cmd_ready(ctx, Path(a.ready_dir), a.ready_id, a.ready_sha)
        cmd_dashboard(ctx)
        return code
    if a.command == "demo":
        ctx = Ctx(dry_run=True, demo=True, platform=a.platform)
        cmd_daily(ctx, shorts=a.shorts or 1)
    else:
        if a.command == "plan":
            eng = plan_due(load_config())
            if not eng:
                return
            a.platform, a.command = eng, "plan-run"
        ctx = Ctx(dry_run=a.dry_run, platform=a.platform if a.command != "stats" else None)
        if a.platform in ("instagram", "hindi", "youtube") and a.command not in ("demo", "approvals-watch"):
            poll_inbox(ctx)
            try:
                sync_approval_status(ctx)
            except Exception as e:  # noqa: BLE001
                log.warning("approval sync: %s", e)          # owner's phone-shared references (Telegram keeps them 24 h)
        if a.command == "inbox":
            pass
        elif a.command == "daily":
            cmd_daily(ctx, shorts=a.shorts)
        elif a.command == "mix":
            make_mix(ctx)
        elif a.command == "long":
            cmd_daily(ctx, shorts=0, force_long=True)
        elif a.command.startswith("ref-breakdown:"):
            cmd_ref_breakdown(ctx, a.command.split(":", 1)[1])
        elif a.command.startswith("visual-ref:"):
            cmd_visual_ref(ctx, a.command.split(":", 1)[1])
        elif a.command == "weekly-insights":
            cmd_weekly_insights()
        elif a.command == "approvals":
            cmd_approvals(ctx)
        elif a.command == "approvals-watch":
            cmd_approvals_watch(ctx)
        elif a.command == "talking-demo":
            cmd_talking_demo(ctx)
        elif a.command == "talking-demo-echo":
            cmd_talking_demo(ctx, engine="echomimic")
        elif a.command == "illustrated-demo":
            cmd_illustrated_demo(ctx)
        elif a.command == "cinematic-demo":
            cmd_cinematic_demo(ctx)
        elif a.command == "long-episode":
            make_long(ctx, [], compilation=True)        # next suspense episode
        elif a.command == "stats":
            cmd_stats(ctx)
            cmd_retention()
        elif a.command == "retention":
            cmd_retention()
        elif a.command.startswith("yt-reauth-hindi:"):
            cmd_yt_reauth(Ctx(dry_run=True, platform="hindi"), a.command.split(":", 1)[1], "hindi")
            cmd_yt_channel_seo(Ctx(dry_run=True, platform="hindi"), "hindi")
        elif a.command.startswith("yt-reauth:"):
            cmd_yt_reauth(ctx, a.command.split(":", 1)[1])
            cmd_retention()
        elif a.command.startswith("yt-channel-seo"):
            cmd_yt_channel_seo(ctx, a.command.split(":", 1)[1] if ":" in a.command else "english")
        elif a.command == "yt-report":
            cmd_yt_report(ctx)
        elif a.command.startswith("collab-draft:"):
            cmd_collab(ctx, a.command.split(":", 1)[1], post=False)
        elif a.command.startswith("collab-post:"):
            cmd_collab(ctx, a.command.split(":", 1)[1], post=True)
        elif a.command == "collab-lookup":
            cmd_collab_lookup(ctx)
        elif a.command == "check":
            cmd_check(ctx)
        elif a.command == "fill":
            cmd_fill(ctx)
        elif a.command == "research":
            cmd_research(ctx)
        elif a.command.startswith("fix-"):
            cmd_fix(ctx, int(a.command.split("-", 1)[1]))
        elif a.command == "plan-run":           # one research-inspired post for the due slot
            os.environ["FORCE_RESEARCH"] = "1"
            cmd_daily(ctx, shorts=1)
        elif a.command == "inspired":          # today's daily post, built from fresh research
            os.environ["FORCE_RESEARCH"] = "1"
            cmd_daily(ctx)
    cmd_dashboard(ctx)
    failed = [p for p in ctx.tracker.posts(20) if p["status"] == "failed"
              and p["created_at"][:10] == datetime.now(ZoneInfo("UTC")).strftime("%Y-%m-%d")]
    return 1 if failed and a.command in ("daily", "mix", "long") else 0


if __name__ == "__main__":
    sys.exit(main())
