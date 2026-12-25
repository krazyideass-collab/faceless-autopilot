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
        if dry or not (core.bot_token() and core.owner_chat(cfg)):
            continue
        name = cfg.deities[it["deity"]]["name_gu"]
        cap = (f"🙏 {name} — આજની reel ({it['format']}, {it['seconds']}s)\n\n"
               f"{it['caption'][:700]}\n\nApprove to post on @{core.handle(cfg)}")
        kb = {"inline_keyboard": [[{"text": "✅ Post", "callback_data": f"bk|post|{it['date']}|{it['deity']}"},
                                   {"text": "❌ Skip", "callback_data": f"bk|skip|{it['date']}|{it['deity']}"}]]}
        try:
            with open(vp, "rb") as fh:
                msg = core.tg("sendVideo", files={"video": fh}, chat_id=core.owner_chat(cfg),
                              caption=cap[:1000], reply_markup=kb, supports_streaming="true")
            it["tg_msg"] = msg["message_id"]
        except Exception as e:  # noqa: BLE001
            log.warning("preview to Telegram failed: %s", e)
    _save(cfg, q)


def _inbox(cfg):
    from autopilot.inbox import Inbox
    ig = core.ig_for_research(cfg)
    owner = core.env("TG_OWNER_CHAT_ID")
    return Inbox(core.bot_token(), cfg.paths.data_dir, ig.uid if ig else None, ig.token if ig else None,
                 cfg.instagram.graph_api_version, core.env("GEMINI_API_KEY"), name="bhakti", label="Bhakti",
                 owner=owner if owner and owner.lstrip("-").isdigit() else None)


def read_taps(cfg) -> None:
    """One pass over the Bhakti bot: ✅/❌ taps, shared reels/links/@handles/screenshots
    (reference inbox) and screen recordings (watched by Gemini)."""
    if not core.bot_token():
        return
    ib = _inbox(cfg)
    try:
        if core.tg("getWebhookInfo").get("url"):
            core.tg("deleteWebhook")
        ups = core.tg("getUpdates", offset=ib.state.get("offset", 0), timeout=0,
                      allowed_updates=["callback_query", "message"])
    except Exception as e:  # noqa: BLE001
        log.warning("getUpdates failed: %s", e)
        return
    q = _queue(cfg)
    watched = sorted({a for d in core.DEITIES for a in cfg.deities[d]["instagram_accounts"]})
    log.info("bot: %d update(s): %s", len(ups), ", ".join(
        ("tap " + str(u["callback_query"].get("data"))) if u.get("callback_query") else
        ("msg " + ("video" if (u.get("message") or {}).get("video") else "photo" if (u.get("message") or {}).get("photo")
                   else repr(((u.get("message") or {}).get("text") or "")[:30]))) for u in ups))
    for u in ups:
        ib.state["offset"] = u["update_id"] + 1
        owner = str(ib.state.get("owner") or core.env("TG_OWNER_CHAT_ID") or "")
        msg = u.get("message")
        if msg:
            is_video = msg.get("video") or str((msg.get("document") or {}).get("mime_type", "")).startswith("video")
            try:
                cap = (msg.get("caption") or "").lower()
                is_photo = msg.get("photo") or str((msg.get("document") or {}).get("mime_type", "")).startswith("image")
                if is_photo and str(msg.get("chat", {}).get("id")) == owner and any(d in cap for d in core.DEITIES):
                    _owner_photo(cfg, msg, cap)
                elif is_video and str(msg.get("chat", {}).get("id")) == owner:
                    _owner_reference(cfg, msg)
                elif str(msg.get("text", "")).startswith("/start") and str(msg.get("chat", {}).get("id")) == owner:
                    core.tg("sendMessage", chat_id=owner, text=(
                        "🙏 Bhakti inbox connected ✓\n\n"
                        "• Daily Meldi Maa + Chamunda Maa reels arrive here for ✅ Post / ❌ Skip.\n"
                        "• Share any reel you like (Instagram → Share → this bot), or send a screen recording "
                        "with “meldi” or “chamunda” in the caption — I'll learn from it.\n"
                        "• Send Maa's photos with caption “meldi photo” or “chamunda photo” — they appear in the reels."))
                else:
                    ib.handle(msg, watched)
            except Exception as e:  # noqa: BLE001
                log.warning("bot message failed: %s", e)
            continue
        cb = u.get("callback_query")
        if not cb or not str(cb.get("data", "")).startswith("bk|"):
            continue
        if str(cb.get("from", {}).get("id")) != owner and str(cb.get("message", {}).get("chat", {}).get("id")) != owner:
            log.warning("bot: tap from %s ignored (owner is %s)", cb.get("from", {}).get("id"), owner)
            continue                                     # only the owner can approve
        _, action, date, deity = cb["data"].split("|")
        log.info("bot: %s %s %s", action, date, deity)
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
    ib._save()
    _save(cfg, q)


def _owner_photo(cfg, msg: dict, cap: str) -> None:
    """A photo sent with "meldi" / "chamunda" in the caption joins that Maa's reel pictures."""
    import requests
    fid = msg["photo"][-1]["file_id"] if msg.get("photo") else msg["document"]["file_id"]
    f = core.tg("getFile", file_id=fid)
    data = requests.get(f"https://api.telegram.org/file/bot{core.bot_token()}/{f['file_path']}", timeout=120).content
    ext = Path(f["file_path"]).suffix or ".jpg"
    saved = []
    for d in core.DEITIES:
        if d in cap:
            folder = core.data(cfg, f"photos/{d}")
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{msg.get('message_id', 0)}{ext}").write_bytes(data)
            saved.append(cfg.deities[d]["name_gu"])
    core.tell_owner("🖼 Photo saved for " + ", ".join(saved) + " — it will appear in the coming reels.", cfg)


def _owner_reference(cfg, msg: dict) -> None:
    """Owner sends the bot a screen recording (video) or reel links / @accounts → engine learns."""
    import re
    from . import research
    text = (msg.get("caption") or msg.get("text") or "")
    low = text.lower()
    deities = [d for d in core.DEITIES if d in low or cfg.deities[d]["name_gu"][:4] in text] or list(core.DEITIES)
    vid = msg.get("video") or (msg.get("document") if str((msg.get("document") or {}).get("mime_type", "")).startswith("video") else None)
    if vid:
        if int(vid.get("file_size") or 0) > 20_000_000:
            core.tell_owner("⚠️ That video is over 20 MB — Telegram bots can't download it. Trim it and send again.")
            return
        f = core.tg("getFile", file_id=vid["file_id"])
        import requests
        data = requests.get(f"https://api.telegram.org/file/bot{core.bot_token()}/{f['file_path']}", timeout=120).content
        learned = [d for d in deities if research.learn_from_video(cfg, d, data, text)]
        core.tell_owner(("🙏 Learned from your reference for " + ", ".join(cfg.deities[d]["name_gu"] for d in learned)
                         + " — it shapes the next reels.") if learned else "⚠️ Couldn't analyse that video (Gemini busy?). Send it again later.")
        return
    links = re.findall(r"https?://(?:www\.)?instagram\.com/(?:reel|p)/[A-Za-z0-9_-]+", text)
    handles = [h.lower() for h in re.findall(r"@([A-Za-z0-9_.]{2,30})", text)]
    if links or handles:
        refs = core.read_json(core.data(cfg, "refs.json"), {"reels": [], "accounts": []})
        refs["reels"] = list(dict.fromkeys(refs["reels"] + links))
        refs["accounts"] = list(dict.fromkeys(refs["accounts"] + handles))
        core.write_json(core.data(cfg, "refs.json"), refs)
        tip = "" if handles else "\nAlso send the account's @username — Instagram only lets the engine read a reel through its account."
        core.tell_owner(f"🙏 Saved {len(links)} reel link(s), {len(handles)} account(s) as references.{tip}")


def approve(cfg, which: str) -> None:
    """Manual approval (GitHub workflow input): meldi | chamunda | both."""
    q = _queue(cfg)
    for it in q:
        if it["status"] == "pending" and which in (it["deity"], "both"):
            it["status"] = "approved"
            it["decided_at"] = core.now(cfg).isoformat(timespec="seconds")
    _save(cfg, q)


def keep_token_fresh(cfg) -> None:
    from .iglogin import IGLogin, is_ig_login_token
    tok = core.env("BK_IG_ACCESS_TOKEN")
    if not is_ig_login_token(tok):
        return
    acc = core.read_json(core.data(cfg, "account.json"), {})
    last = acc.get("refreshed_at")
    if last and datetime.fromisoformat(last) > datetime.now().astimezone() - timedelta(days=6):
        return
    ig = core.ig_for_posting(cfg)
    if not ig:
        return
    res = ig.refresh()
    acc = core.read_json(core.data(cfg, "account.json"), {})
    acc["refreshed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    if res.get("expires_at"):
        acc["expires_at"] = res["expires_at"]
        acc["same_token"] = res.get("same_token")
    core.write_json(core.data(cfg, "account.json"), acc)
    exp = acc.get("expires_at")
    if exp and datetime.fromisoformat(exp) - datetime.now().astimezone() < timedelta(days=10):
        core.tell_owner("⏰ The Instagram posting token expires on " + exp[:10] + ". Generate a new one in the "
                        "Meta app dashboard (Instagram → API setup → Generate token) and update the GitHub "
                        "secret BK_IG_ACCESS_TOKEN.", cfg)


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
        if now - made > timedelta(hours=36):
            # A late tap on an old preview (e.g. made before an image-policy change) never posts.
            it["status"] = "expired"
            core.tell_owner(f"⌛ That {it['deity']} preview from {it['date']} is too old to post. "
                            "Approve one of the new previews instead.", cfg)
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
            yt = _to_youtube(cfg, it, video)
            core.tell_owner(f"✅ Posted {cfg.deities[it['deity']]['name_gu']} reel: {res.get('url', '')}"
                            + (f"\n▶️ YouTube Short: {yt}" if yt else ""))
            log.info("posted %s → %s", it["deity"], res.get("url"))
        except Exception as e:  # noqa: BLE001
            it["error"] = str(e)[:300]
            core.tell_owner(f"⚠️ Posting {it['deity']} reel failed: {str(e)[:300]}")
            log.error("post failed: %s", e)
    core.write_json(core.data(cfg, "posts.json"), posts)
    # keep only the last 14 days of queue history
    cutoff = (now - timedelta(days=14)).strftime("%Y-%m-%d")
    _save(cfg, [x for x in q if x["date"] >= cutoff])


def _to_youtube(cfg, it: dict, video: Path) -> str:
    """Same reel as a YouTube Short on this page's own channel (BK_YT_REFRESH_TOKEN). Never Iron Agora."""
    if not (core.env("BK_YT_REFRESH_TOKEN") and core.env("YT_CLIENT_ID") and core.env("YT_CLIENT_SECRET")):
        return ""
    try:
        from autopilot import youtube
        tok = youtube.access_token(core.env("YT_CLIENT_ID"), core.env("YT_CLIENT_SECRET"), core.env("BK_YT_REFRESH_TOKEN"))
        d = cfg.deities[it["deity"]]
        title = f"{it.get('hook', d['jay'])[:70]} | {d['name_en']} #shorts"
        tags = [t.lstrip("#") for t in it["caption"].split() if t.startswith("#")] + [d["name_en"], "Gujarati", "bhakti"]
        res = youtube.upload(tok, video, title, it["caption"].replace("@" + core.handle(cfg), cfg.channel.name),
                             tags, "22", "public", False, True, "gu")
        vid = res.get("id", "")
        it["youtube"] = f"https://youtube.com/shorts/{vid}" if vid else ""
        return it["youtube"]
    except Exception as e:  # noqa: BLE001
        log.warning("YouTube Short failed: %s", e)
        core.tell_owner(f"⚠️ YouTube Short upload failed: {str(e)[:200]}", cfg)
        return ""


def item_from(cfg, script: dict, result: dict, date: str) -> dict:
    return {"date": date, "deity": script["deity"], "format": script["format"], "hook": script["lines"][0],
            "topic": script.get("topic", ""),
            "caption": writer.caption(cfg, script) + (("\n\n" + result["credits"]) if result.get("credits") else ""),
            "pinned_comment": script.get("pinned_comment", ""), "file": f"{date}/{script['deity']}.mp4",
            "video_path": result["video"],
            "seconds": result["seconds"], "music": result["music"],
            "made_at": core.now(cfg).isoformat(timespec="seconds")}
