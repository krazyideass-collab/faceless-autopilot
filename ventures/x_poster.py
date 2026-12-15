"""Faceless X (Twitter) account on autopilot (global audience).

Each run writes and posts ONE original post in your niche (rotating formats, no repeats).
Revenue comes from X's creator revenue sharing once the account qualifies (X Premium + enough
impressions), plus optional affiliate posts.

Secrets: X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_SECRET (developer portal →
your app → Keys and tokens, with Read and Write permission), GEMINI_API_KEY or ANTHROPIC_API_KEY
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import random
import secrets as pysecrets
import time
from urllib.parse import quote

from .core import State, ask_json, env, http, missing

log = logging.getLogger("ventures.x")
NAME = "x_poster"
URL = "https://api.x.com/2/tweets"


def _pct(s: str) -> str:
    return quote(str(s), safe="~-._")


def oauth1_header(method: str, url: str) -> str:
    """OAuth 1.0a user-context header. JSON bodies are not part of the signature."""
    p = {"oauth_consumer_key": env("X_API_KEY"), "oauth_nonce": pysecrets.token_hex(16),
         "oauth_signature_method": "HMAC-SHA1", "oauth_timestamp": str(int(time.time())),
         "oauth_token": env("X_ACCESS_TOKEN"), "oauth_version": "1.0"}
    params = "&".join(f"{_pct(k)}={_pct(v)}" for k, v in sorted(p.items()))
    base = "&".join([method.upper(), _pct(url), _pct(params)])
    key = f"{_pct(env('X_API_SECRET'))}&{_pct(env('X_ACCESS_SECRET'))}"
    p["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(p.items()))


SYSTEM = ("You run a fast-growing faceless X account. You write original, specific, genuinely useful posts "
          "that people bookmark and reply to. Accuracy first: no invented stats, quotes or news. No hashtag "
          "spam, no engagement bait like 'RT if'. Return only JSON.")


def write_post(c: dict, recent: list[str]) -> dict:
    fmt = random.choice(c.get("formats", ["tip"]))
    return ask_json(SYSTEM, f"""Account niche: {c['niche']}
Audience: {c.get('audience', 'global, English')}
Format for this post: {fmt}
Recent posts (don't repeat ideas): {recent[:30]}
Write ONE post, max {c.get('max_chars', 270)} characters, line breaks allowed, at most 1 hashtag.
JSON: {{"text": "...", "topic": "3-6 word label"}}""", max_tokens=800, temperature=0.95)


def run(cfg: dict, dry: bool = False) -> int:
    c = cfg.get("x", {})
    if not c.get("enabled", True):
        return 0
    need = [] if dry else missing("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")
    if need:
        log.info("x: skipped, missing %s", need)
        return 0
    st = State(NAME)
    if st.posted_today() >= int(c.get("max_posts_per_day", 4)) and not dry:
        return 0
    post = write_post(c, st.get("recent", []))
    text = post["text"].strip()[: int(c.get("max_chars", 270))]
    if dry:
        log.info("[dry] X post: %s", text)
        return 1
    r = http("POST", URL, json={"text": text},
             headers={"Authorization": oauth1_header("POST", URL), "Content-Type": "application/json"})
    if r.status_code >= 400:
        raise RuntimeError(f"X post failed {r.status_code}: {r.text[:300]}")
    tid = r.json()["data"]["id"]
    st.mark(f"x:{tid}", post.get("topic", text[:60]), f"https://x.com/i/status/{tid}")
    st.save()
    return 1
