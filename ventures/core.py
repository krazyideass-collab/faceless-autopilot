"""Shared helpers for the faceless money ventures (deals bot, Pinterest, X, newsletter, stock).

Everything here is designed to run unattended in GitHub Actions:
  * config lives in ventures.yaml, secrets in GitHub Secrets (env vars)
  * small JSON state files in data/ventures/ remember what was already posted
  * the owner gets Telegram alerts for failures and a weekly summary
A venture whose secrets are missing is skipped with a log line, never crashes the run.
"""
from __future__ import annotations

import html
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "ventures"
DATA.mkdir(parents=True, exist_ok=True)
IST = ZoneInfo("Asia/Kolkata")
UA = {"User-Agent": "Mozilla/5.0 (compatible; faceless-autopilot/1.0)"}

log = logging.getLogger("ventures")


# ── config + secrets ──────────────────────────────────────────────────────────
def load_cfg() -> dict:
    from autopilot.config import _load_dotenv  # reuse the .env loader for local runs
    _load_dotenv(ROOT / ".env")
    with open(ROOT / "ventures.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def env(name: str) -> str | None:
    v = os.environ.get(name, "").strip()
    return v or None


def missing(*names: str) -> list[str]:
    return [n for n in names if not env(n)]


def now_ist() -> datetime:
    return datetime.now(IST)


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── state ─────────────────────────────────────────────────────────────────────
class State:
    """Tiny JSON store per venture: seen ids, recent topics, counters, log."""

    def __init__(self, name: str):
        self.path = DATA / f"{name}.json"
        try:
            self.d = json.loads(self.path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            self.d = {}
        self.d.setdefault("seen", {})       # id -> utc timestamp
        self.d.setdefault("recent", [])     # recent topics/titles (for no-repeat prompts)
        self.d.setdefault("log", [])        # last 300 actions
        self.d.setdefault("counts", {})     # yyyy-mm-dd -> n posted

    def seen(self, key: str) -> bool:
        return key in self.d["seen"]

    def mark(self, key: str, title: str = "", url: str = "", extra: dict | None = None):
        self.d["seen"][key] = utcnow()
        if len(self.d["seen"]) > 3000:   # keep newest 3000
            self.d["seen"] = dict(sorted(self.d["seen"].items(), key=lambda kv: kv[1])[-3000:])
        if title:
            self.d["recent"] = ([title] + [t for t in self.d["recent"] if t != title])[:120]
        day = now_ist().strftime("%Y-%m-%d")
        self.d["counts"][day] = self.d["counts"].get(day, 0) + 1
        self.d["log"] = ([{"at": utcnow(), "key": key, "title": title[:140], "url": url, **(extra or {})}]
                         + self.d["log"])[:300]

    def posted_today(self) -> int:
        return self.d["counts"].get(now_ist().strftime("%Y-%m-%d"), 0)

    def get(self, k, default=None):
        return self.d.get(k, default)

    def set(self, k, v):
        self.d[k] = v

    def save(self):
        self.path.write_text(json.dumps(self.d, ensure_ascii=False, indent=1), encoding="utf-8")


# ── LLM (reuses the faceless channel's Claude/Gemini client) ──────────────────
_llm = None


def llm():
    """Returns an object with .complete(system, prompt, max_tokens, temperature), or None."""
    global _llm
    if _llm is None:
        if not (env("ANTHROPIC_API_KEY") or env("GEMINI_API_KEY")):
            return None
        from autopilot.config import load_config
        from autopilot.writer import LLM
        _llm = LLM(load_config(), env("ANTHROPIC_API_KEY"), env("GEMINI_API_KEY"))
    return _llm


def ask_json(system: str, prompt: str, max_tokens: int = 3000, temperature: float = 0.8):
    """LLM call that must return JSON (object or list). Retries once on bad JSON."""
    model = llm()
    if model is None:
        raise RuntimeError("No AI key: set GEMINI_API_KEY (free) or ANTHROPIC_API_KEY")
    last = None
    for _ in range(2):
        text = model.complete(system, prompt, max_tokens, temperature)
        text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
        try:
            starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
            s = min(starts)
            e = max(text.rfind("}"), text.rfind("]"))
            return json.loads(text[s:e + 1])
        except (ValueError, json.JSONDecodeError) as ex:
            last = ex
    raise RuntimeError(f"AI returned invalid JSON: {last}")


# ── HTTP ──────────────────────────────────────────────────────────────────────
def http(method: str, url: str, tries: int = 3, **kw) -> requests.Response:
    kw.setdefault("timeout", 60)
    hdrs = {**UA, **kw.pop("headers", {})}
    for i in range(tries):
        try:
            r = requests.request(method, url, headers=hdrs, **kw)
            if r.status_code in (429, 500, 502, 503, 504) and i < tries - 1:
                time.sleep(min(int(r.headers.get("Retry-After", 5 * (i + 1)) or 5), 60))
                continue
            return r
        except requests.RequestException:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))
    return r


# ── Telegram (used by the deals bot AND for owner alerts) ─────────────────────
def tg(method: str, token: str | None = None, files=None, **params) -> dict:
    token = token or env("TG_BOT_TOKEN")
    r = http("POST", f"https://api.telegram.org/bot{token}/{method}",
             data=params if files else None, json=None if files else params, files=files)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not body.get("ok"):
        raise RuntimeError(f"Telegram {method} failed: {r.status_code} {r.text[:300]}")
    return body["result"]


def notify(text: str, document: Path | None = None) -> bool:
    """Message the owner (TG_OWNER_CHAT_ID). Never raises."""
    if missing("TG_BOT_TOKEN", "TG_OWNER_CHAT_ID"):
        log.info("owner alert (Telegram not set up): %s", text[:300])
        return False
    try:
        if document:
            with open(document, "rb") as f:
                tg("sendDocument", chat_id=env("TG_OWNER_CHAT_ID"), caption=text[:1000],
                   files={"document": (document.name, f)})
        else:
            tg("sendMessage", chat_id=env("TG_OWNER_CHAT_ID"), text=text[:4000],
               disable_web_page_preview=True)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("owner alert failed: %s", e)
        return False


def update_github_secret(name: str, value: str) -> bool:
    """Store a rotated token back into this repo's Actions secrets (needs GH_PAT with
    'Secrets: read and write' on this repo). Lets OAuth refresh tokens rotate with no human."""
    pat, repo = env("GH_PAT"), env("GITHUB_REPOSITORY")
    if not (pat and repo):
        return False
    try:
        import base64

        from nacl import encoding, public
        h = {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github+json"}
        pk = http("GET", f"https://api.github.com/repos/{repo}/actions/secrets/public-key", headers=h).json()
        box = public.SealedBox(public.PublicKey(pk["key"].encode(), encoding.Base64Encoder()))
        enc = base64.b64encode(box.encrypt(value.encode())).decode()
        r = http("PUT", f"https://api.github.com/repos/{repo}/actions/secrets/{name}", headers=h,
                 json={"encrypted_value": enc, "key_id": pk["key_id"]})
        return r.status_code in (201, 204)
    except Exception as e:  # noqa: BLE001
        log.warning("could not update secret %s: %s", name, e)
        return False


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)
