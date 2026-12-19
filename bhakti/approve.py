"""Owner approval over Telegram, then posting to this handle's Instagram.

Flow:
  daily run  → 2 reels rendered → sent to the owner's Telegram with ✅ Post / ❌ Skip buttons
             → queue.json lists them as 'pending'
  slot runs  → read button taps (getUpdates) → approved reels are posted at the next slot
             → owner gets the Instagram link; skipped/expired ones are dropped
Fallback without Telegram: GitHub → Actions → Bhakti reels → Run workflow → approve = meldi|chamunda|both.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

from . import core, writer

log = logging.getLogger("bhakti.approve")


def _queue(cfg):
    return core.read_json(core.data(cfg, "queue.json"), [])


def _save(cfg, q):
    core.write_json(core.data(cfg, "queue.json"), q)


def enqueue(cfg, items: list[dict], dry: bool = False) -> None:
    q = _queue(cfg)
    for it in items:
        q = [x for x in q if not (x["date"] == it["date"] and x["deity"] == it["deity"])]
        vp = it.pop("video_path", None)
        it["status"] = "pending"
        q.append(it)
        if dry or not (core.env("TG_BOT_TOKEN") and core.env("TG_OWNER_CHAT_ID")):
            continue
        name = cfg.deities[it["deity"]]["name_gu"]
        cap = (f"🙏 {name} — આજની reel ({it['format']}, {it['seconds']}s)\n\n"
               f"{it['caption'][:700]}\n\nApprove to post on @{cfg.channel.handle}")
        kb = {"inline_keyboard": [[{"text": "✅ Post", "callback_data": f"bk|post|{it['date']}|{it['deity']}"},
                                   {"text": "❌ Skip", "callback_data": f"bk|skip|{it['date']}|{it['deity']}"}]]}
        try:
            with open(vp, "rb") as fh:
                msg = core.tg("sendVideo", files={"video": fh}, chat_id=core.env("TG_OWNER_CHAT_ID"),
                              caption=cap[:1000], reply_markup=kb, supports_streaming="true")
            it["tg_msg"] = msg["message_id"]
        except Exception as e:  # noqa: BLE001
            log.warning("preview to Telegram failed: %s", e)
    _save(cfg, q)


def read_taps(cfg) -> None:
    if not core.env("TG_BOT_TOKEN"):
        return
    off_file = core.data(cfg, "tg_offset.json")
    off = core.read_json(off_file, {"offset": 0})["offset"]
    try:
        ups = core.tg("getUpdates", offset=off, timeout=0, allowed_updates=["callback_query", "message"])
    except Exception as e:  # noqa: BLE001
        log.warning("getUpdates failed: %s", e)
        return
    q = _queue(cfg)
    owner = str(core.env("TG_OWNER_CHAT_ID") or "")
    for u in ups:
        off = max(off, u["update_id"] + 1)
        cb = u.get("callback_query")
        if not cb or not str(cb.get("data", "")).startswith("bk|"):
            continue
        if str(cb.get("from", {}).get("id")) != owner and str(cb.get("message", {}).get("chat", {}).get("id")) != owner:
            continue                                     # only the owner can approve
        _, action, date, deity = cb["data"].split("|")
        for it in q:
            if it["date"] == date and it["deity"] == deity and it["status"] in ("pending", "approved"):
                it["status"] = "approved" if action == "post" else "skipped"
                it["decided_at"] = core.now(cfg).isoformat(timespec="seconds")
        try:
            core.tg("answerCallbackQuery", callback_query_id=cb["id"],
                    text="✅ Approved — it goes out at the next posting slot" if action == "post" else "❌ Skipped")
            core.tg("editMessageReplyMarkup", chat_id=cb["message"]["chat"]["id"],
                    message_id=cb["message"]["message_id"], reply_markup={"inline_keyboard": [[{
                        "text": "✅ Approved" if action == "post" else "❌ Skipped", "callback_data": "bk|noop|x|x"}]]})
        except Exception:  # noqa: BLE001
            pass
    core.write_json(off_file, {"offset": off})
    _save(cfg, q)


def approve(cfg, which: str) -> None:
    """Manual approval (GitHub workflow input): meldi | chamunda | both."""
    q = _queue(cfg)
    for it in q:
        if it["status"] == "pending" and which in (it["deity"], "both"):
            it["status"] = "approved"
            it["decided_at"] = core.now(cfg).isoformat(timespec="seconds")
    _save(cfg, q)


def publish_due(cfg, queue_dir: Path, dry: bool = False) -> None:
    q = _queue(cfg)
    now = core.now(cfg)
    ig = None
    posts = core.read_json(core.data(cfg, "posts.json"), [])
    for it in q:
        made = datetime.fromisoformat(it["made_at"])
        if it["status"] == "pending" and now - made > timedelta(hours=cfg.approval.expire_hours):
            it["status"] = "expired"
            continue
        if it["status"] != "approved":
            continue
        video = queue_dir / it["file"]
        if not video.exists():
            log.warning("approved reel missing on disk: %s", video)
            continue
        if dry:
            log.info("DRY: would post %s", video)
            continue
        ig = ig or core.ig_for_posting(cfg)
        if not ig:
            core.tell_owner("⚠️ Reel approved, but BK_IG_USER_ID / BK_IG_ACCESS_TOKEN aren't set yet — "
                            "it stays approved and will post once the Instagram token is added.")
            break
        try:
            res = ig.publish_reel(video, it["caption"], share_to_feed=cfg.instagram.share_to_feed)
            it.update(status="posted", media_id=res["id"], url=res.get("url", ""),
                      posted_at=now.isoformat(timespec="seconds"))
            try:   # pin-style first comment (needs instagram_manage_comments; ignored if missing)
                import requests
                requests.post(f"{ig.base}/{res['id']}/comments", timeout=30,
                              data={"message": it.get("pinned_comment", ""), "access_token": ig.token})
            except Exception:  # noqa: BLE001
                pass
            posts.append({"date": it["date"], "deity": it["deity"], "format": it["format"],
                          "hook": it.get("hook", ""), "media_id": res["id"], "url": res.get("url", ""),
                          "posted_at": it["posted_at"]})
            core.tell_owner(f"✅ Posted {cfg.deities[it['deity']]['name_gu']} reel: {res.get('url', '')}")
            log.info("posted %s → %s", it["deity"], res.get("url"))
        except Exception as e:  # noqa: BLE001
            it["error"] = str(e)[:300]
            core.tell_owner(f"⚠️ Posting {it['deity']} reel failed: {str(e)[:300]}")
            log.error("post failed: %s", e)
    core.write_json(core.data(cfg, "posts.json"), posts)
    # keep only the last 14 days of queue history
    cutoff = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    _save(cfg, [x for x in q if x["date"] >= cutoff])


def item_from(cfg, script: dict, result: dict, date: str) -> dict:
    return {"date": date, "deity": script["deity"], "format": script["format"], "hook": script["lines"][0],
            "topic": script.get("topic", ""), "caption": writer.caption(cfg, script),
            "pinned_comment": script.get("pinned_comment", ""), "file": f"{date}/{script['deity']}.mp4",
            "video_path": result["video"],
            "seconds": result["seconds"], "music": result["music"],
            "made_at": core.now(cfg).isoformat(timespec="seconds")}
