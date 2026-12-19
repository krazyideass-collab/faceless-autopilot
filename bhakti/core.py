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


def ig_for_posting(cfg):
    """This handle's own Instagram account (never the Iron Agora one)."""
    from autopilot.instagram import IG
    uid, tok = env("BK_IG_USER_ID"), env("BK_IG_ACCESS_TOKEN")
    return IG(uid, tok, cfg.instagram.graph_api_version) if uid and tok else None


def ig_for_research(cfg):
    """Business Discovery works from any Professional account: ours, else the existing one."""
    from autopilot.instagram import IG
    for u, t in (("BK_IG_USER_ID", "BK_IG_ACCESS_TOKEN"), ("IG_USER_ID", "IG_ACCESS_TOKEN")):
        if env(u) and env(t):
            try:
                return IG(env(u), env(t), cfg.instagram.graph_api_version)
            except Exception as e:  # noqa: BLE001
                log.warning("Instagram (%s) unavailable: %s", u, e)
    return None


# ───────────── Telegram (owner chat) ─────────────
def tg(method: str, files=None, **params):
    tok = env("TG_BOT_TOKEN")
    if not tok:
        raise RuntimeError("TG_BOT_TOKEN not set")
    for k, v in list(params.items()):
        if isinstance(v, (dict, list)):
            params[k] = json.dumps(v, ensure_ascii=False)
    r = requests.post(f"https://api.telegram.org/bot{tok}/{method}", data=params, files=files, timeout=300)
    j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not j.get("ok"):
        raise RuntimeError(f"Telegram {method}: {r.status_code} {r.text[:300]}")
    return j["result"]


def tell_owner(text: str) -> None:
    try:
        if env("TG_OWNER_CHAT_ID"):
            tg("sendMessage", chat_id=env("TG_OWNER_CHAT_ID"), text=text[:4000],
               disable_web_page_preview="true")
    except Exception as e:  # noqa: BLE001
        log.warning("Telegram message failed: %s", e)
