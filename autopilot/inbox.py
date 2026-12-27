"""Reference inbox: the owner shares Reels/Shorts from their phone to a private Telegram bot.

Flow (no scraping, official APIs only):
1. Owner: Instagram → Share → Telegram → the inbox bot (or pastes a YouTube Shorts link).
2. Every engine run polls the bot (Telegram keeps updates for 24 h; three runs a day cover it).
3. A link whose account is already watched is matched automatically (Business Discovery finds
   the Reel among that account's posts). Otherwise the bot asks "Which account is this?" and the
   owner replies with @handle — or sends a screenshot, which Gemini reads the handle from.
4. Resolved references go to data/inbox/references.json; research.gather() treats them as
   owner-picked references (ranked first) and their accounts join the right engine's watch-list
   (Hindi if the account posts in Devanagari, else English).

Security: the first chat that sends /start becomes the owner; everyone else is ignored.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from datetime import datetime
from pathlib import Path

import requests

log = logging.getLogger(__name__)
TG = "https://api.telegram.org/bot{token}/{method}"
URL_RE = re.compile(r"https?://(?:www\.|m\.)?(?:instagram\.com/(?:reel|reels|p)/[A-Za-z0-9_-]+|"
                    r"youtube\.com/(?:shorts/|watch\?v=|live/)[A-Za-z0-9_-]+|youtu\.be/[A-Za-z0-9_-]+)[^\s]*")
HANDLE_RE = re.compile(r"^@?([A-Za-z0-9._]{2,30})$")


def _tg(token: str, method: str, **params) -> dict:
    r = requests.post(TG.format(token=token, method=method), json=params, timeout=40)
    if not r.ok:
        log.warning("inbox: Telegram %s failed %s: %s", method, r.status_code, r.text[:200])
        return {}
    return r.json()


def _shortcode(url: str) -> str:
    m = (re.search(r"/(?:reel|reels|p|shorts|live)/([A-Za-z0-9_-]+)", url) or re.search(r"youtu\.be/([A-Za-z0-9_-]+)", url)
         or re.search(r"[?&]v=([A-Za-z0-9_-]+)", url))
    return m.group(1) if m else ""


def _clean(url: str) -> str:
    sc = _shortcode(url)
    if "instagram.com" in url:
        return f"https://www.instagram.com/reel/{sc}/"
    return f"https://www.youtube.com/shorts/{sc}"


class Inbox:
    def __init__(self, token: str, data_dir: str, ig_uid: str | None = None, ig_token: str | None = None,
                 graph_version: str = "v25.0", gemini_key: str | None = None, name: str = "instagram",
                 label: str = "Iron Agora", owner: int | str | None = None):
        self.token, self.ig_uid, self.ig_token, self.v, self.gkey = token, ig_uid, ig_token, graph_version, gemini_key
        self.label = label
        self.fixed_engine = None if label == "Iron Agora" else label
        self.data_dir = data_dir
        self.dir = Path(data_dir) / "inbox"
        self.dir.mkdir(parents=True, exist_ok=True)
        # one state (owner + offset) per bot; all bots share one reference list
        self.name = name
        self.state_file = self.dir / ("state.json" if name == "instagram" else f"state-{name}.json")
        self.refs_file = self.dir / "references.json"
        self.state = json.loads(self.state_file.read_text()) if self.state_file.exists() else {}
        self.refs = json.loads(self.refs_file.read_text()) if self.refs_file.exists() else []
        if owner and not self.state.get("owner"):
            self.state["owner"] = int(owner)

    # ── storage ──
    def _save(self) -> None:
        self.state_file.write_text(json.dumps(self.state, indent=2))
        self.refs_file.write_text(json.dumps(self.refs, indent=2, ensure_ascii=False))

    def _say(self, text: str) -> None:
        if self.state.get("owner"):
            _tg(self.token, "sendMessage", chat_id=self.state["owner"], text=text)

    # ── Instagram lookups (official Business Discovery) ──
    def _account(self, handle: str) -> dict | None:
        if not (self.ig_uid and self.ig_token):
            return None
        f = (f"business_discovery.username({handle}){{username,media.limit(50)"
             "{caption,permalink,like_count,comments_count}}")
        r = requests.get(f"https://graph.facebook.com/{self.v}/{self.ig_uid}",
                         params={"fields": f, "access_token": self.ig_token}, timeout=30)
        return r.json().get("business_discovery") if r.ok else None

    def _lang(self, acct: dict) -> str:
        caps = " ".join((m.get("caption") or "") for m in acct.get("media", {}).get("data", [])[:15])
        dev = sum("\u0900" <= ch <= "\u097f" for ch in caps)
        return "hindi" if dev > 40 else "english"

    def _match_known(self, sc: str, accounts: list[str]) -> str | None:
        for h in accounts:
            a = self._account(h)
            if a and any(sc in (m.get("permalink") or "") for m in a.get("media", {}).get("data", [])):
                return h
        return None

    def _handle_from_screenshot(self, file_id: str) -> str | None:
        if not self.gkey:
            return None
        f = _tg(self.token, "getFile", file_id=file_id).get("result", {})
        if not f.get("file_path"):
            return None
        img = requests.get(f"https://api.telegram.org/file/bot{self.token}/{f['file_path']}", timeout=60).content
        r = requests.post("https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent",
                          params={"key": self.gkey}, timeout=90, json={"contents": [{"parts": [
                              {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(img).decode()}},
                              {"text": "This is a screenshot of an Instagram Reel or YouTube Short. Reply with ONLY "
                                       "the posting account's username/handle (no @), or NONE."}]}]})
        try:
            t = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip().lstrip("@").split()[0]
            return None if t.upper() == "NONE" else t
        except Exception:  # noqa: BLE001
            return None

    def _resolve(self, ref: dict, handle: str) -> None:
        handle = handle.lstrip("@").strip().lower()
        acct = self._account(handle)
        if self.ig_uid and self.ig_token and not acct:
            self._say(f"⚠️ I can't read @{handle} — it may be a personal account (only creator/business "
                      "accounts can be studied) or the name is misspelt. Try again or skip.")
            return
        eng = self.fixed_engine or (self._lang(acct) if acct else "english")
        ref.update(handle=handle, status="ready", engine=eng,
                   resolved_at=datetime.now().isoformat(timespec="seconds"))
        ref["told"] = True
        self._say(f"Added ✓ @{handle} → {ref['engine'].title()} engine. It'll be studied on the next research day.")

    # ── main ──
    def poll(self, watched: list[str]) -> int:
        me = _tg(self.token, "getMe").get("result", {})
        log.info("inbox: bot @%s", me.get("username"))
        wh = _tg(self.token, "getWebhookInfo").get("result", {})
        if wh.get("url"):
            log.warning("inbox: bot has a webhook set — removing it so updates can be polled")
            _tg(self.token, "deleteWebhook")
        offset = self.state.get("offset", 0)
        res = _tg(self.token, "getUpdates", offset=offset, timeout=0)
        log.info("inbox: getUpdates ok=%s updates=%d (offset %s)", res.get("ok"), len(res.get("result", [])), offset)
        new = 0
        for upd in res.get("result", []):
            self.state["offset"] = upd["update_id"] + 1
            new += self.handle(upd.get("message") or {}, watched)
        # confirm references that were matched outside the chat (e.g. looked up by Claude)
        if self.state.get("owner"):
            done = [r for r in self.refs if r["status"] == "ready" and r.get("handle") and not r.get("told")
                    and r.get("added_at", "") >= self.state.get("since", "2026-12-20")]
            if done and ((self.name == "instagram") or all("youtube" in r["url"] for r in done)):
                self._say("All set ✓ No need to reply — I found the accounts myself:\n" +
                          "\n".join(f"• @{r['handle']}" for r in done))
            for r in self.refs:
                if r["status"] == "ready":
                    r["told"] = True
        self._save()
        return new

    def handle(self, msg: dict, watched: list[str]) -> int:
        """One incoming message from the bot: returns how many new references it added."""
        new = 0
        chat = msg.get("chat", {}).get("id")
        text = (msg.get("text") or msg.get("caption") or "").strip()
        if not self.state.get("owner") and msg.get("chat", {}).get("type") == "private":
            self.state["owner"] = chat          # first private chat to write = the owner
            self._say(f"{self.label} inbox connected ✓ Share any Reel or Short here and I'll learn from it.")
            if text.startswith("/start") or not URL_RE.search(text):
                return 0
        if text.startswith("/start"):
            return 0
        if chat != self.state["owner"]:
            return 0                                   # strangers are ignored
        m = re.match(r"^\s*(approve|reject|yes|no|ok|post|drop)\s*v\s*#?(\d+)\s*\W*$", text, re.I)
        if m:                                          # owner's go / no-go on a finished video
            from .approvals import record_decision
            reply = record_decision(self.data_dir, int(m.group(2)),
                                    m.group(1).lower() in ("approve", "yes", "ok", "post"))
            if reply:
                self._say(reply)
            return 0
        m = re.match(r"^\s*(approve|reject|yes|no)\s*#?(\d+)\s*$", text, re.I)
        if m:                                          # answers to the weekly proposals
            from .proposals import decide
            self._say(decide(self.data_dir, int(m.group(2)), m.group(1).lower() in ("approve", "yes")))
            return 0
        pending = next((r for r in reversed(self.refs) if r["status"] == "needs_handle"), None)
        urls = [_clean(u) for u in URL_RE.findall(text)]
        if msg.get("photo") and pending:
            h = self._handle_from_screenshot(msg["photo"][-1]["file_id"])
            self._resolve(pending, h) if h else self._say("Couldn't read the account name — reply with @handle.")
            return 0
        if not urls and pending and HANDLE_RE.match(text):
            self._resolve(pending, HANDLE_RE.match(text).group(1))
            return 0
        for u in urls:
            if any(r["url"] == u for r in self.refs):
                self._say("Already in the inbox ✓")
                continue
            ref = {"url": u, "platform": "youtube" if "youtube" in u else "instagram",
                   "added_at": datetime.now().isoformat(timespec="seconds"), "status": "needs_handle"}
            self.refs.append(ref)
            new += 1
            if ref["platform"] == "youtube":
                ref.update(status="ready", engine="both")     # YouTube links are watched directly
                self._say("Added ✓ YouTube Short — it'll be watched and studied on the next research day.")
                continue
            known = self._match_known(_shortcode(u), watched)
            if known:
                self._resolve(ref, known)
            else:
                self._say("Got it 👍 Which account posted this? Reply with the @handle, or send a screenshot.")
        return new

    def for_engine(self, platform: str) -> tuple[list[str], list[str]]:
        """(reference urls, account handles) for an engine: instagram → english, hindi → hindi."""
        want = {"hindi": "hindi"}.get(platform, "english")
        ready = [r for r in self.refs if r["status"] == "ready" and r.get("engine") in (want, "both")]
        return [r["url"] for r in ready], sorted({r["handle"] for r in ready if r.get("handle")})
