"""Instagram API with Instagram Login — posting for a Creator account with NO Facebook Page.

Token: generated in the Meta app dashboard (Instagram → API setup with Instagram business login),
starts with "IG". Host graph.instagram.com. Long-lived tokens last 60 days; refresh() extends them
(the engine refreshes weekly and warns the owner on Telegram 10 days before expiry).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import requests

from autopilot.instagram import IG

log = logging.getLogger("bhakti.iglogin")


def is_ig_login_token(tok: str | None) -> bool:
    return bool(tok) and tok.startswith("IG")


class IGLogin(IG):
    def __init__(self, token: str, version: str = "v25.0"):
        self.token, self.v = token, version
        self.base = f"https://graph.instagram.com/{version}"
        me = self._check(requests.get(f"{self.base}/me", params={
            "fields": "user_id,username", "access_token": token}, timeout=30), "me")
        self.uid = str(me.get("user_id") or me.get("id"))
        self.username = me.get("username", "")

    def _use_page_token(self) -> None:   # no Facebook Page in this flow
        return

    def refresh(self) -> dict:
        """Extends the long-lived token to 60 days from now (token must be ≥24 h old)."""
        r = requests.get("https://graph.instagram.com/refresh_access_token", timeout=30,
                         params={"grant_type": "ig_refresh_token", "access_token": self.token})
        if r.status_code >= 400:
            log.info("IG token refresh: %s %s", r.status_code, r.text[:160])
            return {}
        j = r.json()
        j["expires_at"] = (datetime.now(timezone.utc) + timedelta(seconds=int(j.get("expires_in", 0)))).isoformat()
        j["same_token"] = j.get("access_token") == self.token
        j.pop("access_token", None)
        return j
