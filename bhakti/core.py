"""Shared plumbing for the bhakti engine: config, secrets, state files, Telegram."""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

from autopilot.config import ROOT, Config, _load_dotenv

log = logging.getLogger("bhakti")
DEITIES = ("meldi", "chamunda")


def load() -> Config:
    _load_dotenv(ROOT / ".env")
    cfg = Config(yaml.safe_load((ROOT / "bhakti.yaml").read_text(encoding="utf-8")))
    for k in ("output_dir", "data_dir"):
        p = ROOT / cfg["paths"][k]
        p.mkdir(parents=True, exist_ok=True)
        cfg["paths"][k] = str(p)
    cfg["platform"] = "bhakti"
    return cfg


def env(name: str) -> str | None:
    v = os.environ.get(name, "").strip()
    return v or None


def now(cfg) -> datetime:
    return datetime.now(ZoneInfo(cfg.channel.timezone))


def data(cfg, name: str) -> Path:
    return Path(cfg.paths.data_dir) / name


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def llm(cfg):
    from autopilot.writer import LLM
    return LLM(cfg, env("ANTHROPIC_API_KEY"), env("GEMINI_API_KEY"), [env("GEMINI_API_KEY_2") or ""])


def yt_token() -> str | None:
    if all(env(k) for k in ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")):
        from autopilot.youtube import access_token
        try:
            return access_token(env("YT_CLIENT_ID"), env("YT_CLIENT_SECRET"), env("YT_REFRESH_TOKEN"))
        except Exception as e:  # noqa: BLE001
            log.warning("YouTube token unavailable: %s", e)
    return None


def _discover(cfg, tok: str) -> dict:
    """Find this handle's Instagram id + username from the token alone (Page or user token),
    so only BK_IG_ACCESS_TOKEN has to be added. Cached in data/bhakti/account.json."""
    cache = data(cfg, "account.json")
    acc = read_json(cache, {})
    if acc.get("token_tail") == tok[-6:] and acc.get("id"):
        return acc
    base = f"https://graph.facebook.com/{cfg.instagram.graph_api_version}"
    found = []
    try:   # user token: every Page it manages
        r = requests.get(f"{base}/me/accounts", timeout=30, params={
            "fields": "name,instagram_business_account{id,username}", "access_token": tok})
        if r.status_code < 400:
            found = [p["instagram_business_account"] for p in r.json().get("data", [])
                     if p.get("instagram_business_account")]
        if not found:   # Page token: the Page itself
            r = requests.get(f"{base}/me", timeout=30, params={
                "fields": "name,instagram_business_account{id,username}", "access_token": tok})
            if r.status_code < 400 and r.json().get("instagram_business_account"):
                found = [r.json()["instagram_business_account"]]
    except Exception as e:  # noqa: BLE001
        log.warning("Instagram account lookup failed: %s", e)
    want = cfg.channel.handle.lower()
    pick = next((a for a in found if a.get("username", "").lower() == want), None)
    if not pick:   # prefer an account whose name looks like this page, never Iron Agora's
        pick = next((a for a in found if any(w in a.get("username", "").lower() for w in ("meldi", "chamunda"))),
                    None) or (found[0] if len(found) == 1 else None)
    if pick:
        acc = {"id": pick["id"], "username": pick.get("username", ""), "token_tail": tok[-6:]}
        write_json(cache, acc)
        log.info("Instagram: posting as @%s", acc["username"])
    return acc if pick else {}


def handle(cfg) -> str:
    """The real Instagram username (from the API once the token is in), else bhakti.yaml's."""
    acc = read_json(data(cfg, "account.json"), {})
    return acc.get("username") or cfg.channel.handle


def ig_for_posting(cfg):
    """This handle's own Instagram account (never the Iron Agora one).
    Accepts an Instagram-Login token (starts with "IG", no Facebook Page needed) or a Page token."""
    from autopilot.instagram import IG
    tok = env("BK_IG_ACCESS_TOKEN")
    if not tok:
        return None
    from .iglogin import IGLogin, is_ig_login_token
    if is_ig_login_token(tok):
        try:
            ig = IGLogin(tok, cfg.instagram.graph_api_version)
        except Exception as e:  # noqa: BLE001
            tell_owner(f"⚠️ Instagram token not accepted ({str(e)[:160]}). It may have expired — "
                       "generate a new one and update BK_IG_ACCESS_TOKEN.", cfg)
            return None
        acc = read_json(data(cfg, "account.json"), {})
        if acc.get("username") != ig.username or acc.get("id") != ig.uid:
            acc.update(id=ig.uid, username=ig.username, token_tail=tok[-6:], api="instagram_login")
            write_json(data(cfg, "account.json"), acc)
            log.info("Instagram: posting as @%s (Instagram Login, no Facebook Page)", ig.username)
        return ig
    uid = env("BK_IG_USER_ID") or cfg.instagram.get("user_id") or _discover(cfg, tok).get("id")
    if not uid:
        tell_owner("⚠️ BK_IG_ACCESS_TOKEN is set, but no Instagram account linked to it was found. "
                   "Check the new account is a Creator account linked to its Facebook Page.")
        return None
    return IG(uid, tok, cfg.instagram.graph_api_version)


def ig_for_research(cfg):
    """Business Discovery works from any Professional account: ours, else the existing one."""
    from autopilot.instagram import IG
    from .iglogin import is_ig_login_token
    if env("BK_IG_ACCESS_TOKEN") and not is_ig_login_token(env("BK_IG_ACCESS_TOKEN")):
        ig = ig_for_posting(cfg)   # Business Discovery needs a Facebook-login token
        if ig:
            return ig
    for u, t in (("IG_USER_ID", "IG_ACCESS_TOKEN"),):
        if env(u) and env(t):
            try:
                return IG(env(u), env(t), cfg.instagram.graph_api_version)
            except Exception as e:  # noqa: BLE001
                log.warning("Instagram (%s) unavailable: %s", u, e)
    return None


# ───────────── Telegram (owner chat) ─────────────
def bot_token() -> str | None:
    """@BhaktiReelsInbox_bot (BK_INBOX_BOT_TOKEN) — previews, approvals and references in one
    place; falls back to the shared TG_BOT_TOKEN until it is added."""
    return env("BK_INBOX_BOT_TOKEN") or env("TG_BOT_TOKEN")


def owner_chat(cfg=None) -> str | None:
    if env("TG_OWNER_CHAT_ID"):
        return env("TG_OWNER_CHAT_ID")
    if cfg is not None:   # set by the first private message to the Bhakti bot
        o = read_json(data(cfg, "inbox/state-bhakti.json"), {}).get("owner")
        return str(o) if o else None
    return None


def tg(method: str, files=None, **params):
    tok = bot_token()
    if not tok:
        raise RuntimeError("No Telegram bot token (BK_INBOX_BOT_TOKEN / TG_BOT_TOKEN)")
    for k, v in list(params.items()):
        if isinstance(v, (dict, list)):
            params[k] = json.dumps(v, ensure_ascii=False)
    r = requests.post(f"https://api.telegram.org/bot{tok}/{method}", data=params, files=files, timeout=300)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not j.get("ok"):
        raise RuntimeError(f"Telegram {method}: {r.status_code} {r.text[:300]}")
    return j["result"]


def tell_owner(text: str, cfg=None) -> None:
    try:
        chat = owner_chat(cfg or load())
        if chat:
            tg("sendMessage", chat_id=chat, text=text[:4000],
               disable_web_page_preview="true")
    except Exception as e:  # noqa: BLE001
        log.warning("Telegram message failed: %s", e)
