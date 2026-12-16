"""Facebook Page Reels publishing (same never-expiring Page token used for Instagram).

Needs the Page token to include pages_manage_posts, pages_read_engagement, pages_show_list.
Flow: start upload session -> upload bytes to rupload -> finish with PUBLISHED -> poll.
"""
from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)


class FBPage:
    def __init__(self, token: str, page_id: str | None = None, version: str = "v25.0"):
        self.token, self.v = token, version
        self.base = f"https://graph.facebook.com/{version}"
        self.page_id = page_id or self._me()

    def _check(self, r: requests.Response, what: str) -> dict:
        if r.status_code >= 400:
            raise RuntimeError(f"Facebook {what} {r.status_code}: {r.text[:400]}")
        return r.json()

    def _me(self) -> str:
        return self._check(requests.get(f"{self.base}/me", params={
            "fields": "id,name", "access_token": self.token}, timeout=30), "me")["id"]

    def publish_reel(self, path: Path, description: str, timeout_s: int = 900) -> dict:
        start = self._check(requests.post(f"{self.base}/{self.page_id}/video_reels", data={
            "upload_phase": "start", "access_token": self.token}, timeout=60), "reel start")
        vid = start["video_id"]
        upload_url = start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{self.v}/{vid}"
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            self._check(requests.post(upload_url, data=f, timeout=1800, headers={
                "Authorization": f"OAuth {self.token}", "offset": "0",
                "file_size": str(size)}), "reel upload")
        self._check(requests.post(f"{self.base}/{self.page_id}/video_reels", data={
            "upload_phase": "finish", "video_id": vid, "video_state": "PUBLISHED",
            "description": description[:2200], "access_token": self.token}, timeout=60),
            "reel finish")
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            st = self._check(requests.get(f"{self.base}/{vid}", params={
                "fields": "status,permalink_url", "access_token": self.token}, timeout=30), "status")
            s = st.get("status", {})
            if s.get("video_status") == "ready" or s.get("publishing_phase", {}).get("status") == "complete":
                link = st.get("permalink_url", "")
                if link and link.startswith("/"):
                    link = "https://www.facebook.com" + link
                return {"id": vid, "url": link or f"https://www.facebook.com/reel/{vid}"}
            if s.get("video_status") == "error":
                raise RuntimeError(f"Facebook processing error: {s}")
            time.sleep(10)
        return {"id": vid, "url": f"https://www.facebook.com/reel/{vid}"}  # published, still processing

    def video_stats(self, video_id: str) -> dict:
        try:
            r = requests.get(f"{self.base}/{video_id}/video_insights", params={
                "metric": "blue_reels_play_count,post_video_likes_by_reaction_type",
                "access_token": self.token}, timeout=30)
            out = {}
            for m in self._check(r, "insights").get("data", []):
                v = (m.get("values") or [{}])[0].get("value", 0)
                out[m["name"]] = sum(v.values()) if isinstance(v, dict) else v
            return out
        except Exception as e:  # noqa: BLE001
            log.warning("FB stats failed for %s: %s", video_id, e)
            return {}
