"""Instagram Reels publishing via the Graph API (Facebook Login path, resumable upload).

Needs: an Instagram Professional (Business/Creator) account linked to a Facebook Page,
a Meta app with instagram_basic + instagram_content_publish + pages_show_list +
pages_read_engagement, and a long-lived Page access token (does not expire).
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import requests

log = logging.getLogger(__name__)


def ig_ready(path: Path) -> Path:
    """Instagram's upload server rejects heavy files ("ProcessingFailedError"). Make an
    Instagram-spec copy: H.264 high, 30 fps, <= 8 Mbps, AAC 128 kbps 48 kHz stereo, faststart.
    YouTube/Facebook keep the full-quality master."""
    import subprocess
    out = path.with_name(path.stem + "_ig.mp4")
    if out.exists() and out.stat().st_mtime >= path.stat().st_mtime:
        return out
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
           "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2,fps=30",
           "-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-crf", "21",
           "-maxrate", "8M", "-bufsize", "16M", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(cmd, check=True, timeout=900)
        log.info("Instagram copy: %.1f MB → %.1f MB", path.stat().st_size / 1e6, out.stat().st_size / 1e6)
        return out
    except Exception as e:  # noqa: BLE001
        log.warning("Instagram copy failed (%s) — uploading the master", e)
        return path


class IG:
    def __init__(self, ig_user_id: str, token: str, version: str = "v25.0"):
        self.uid, self.token, self.v = ig_user_id, token, version
        self.base = f"https://graph.facebook.com/{version}"
        self._use_page_token()

    def _use_page_token(self) -> None:
        """Video uploads (rupload) only accept the linked Page's token. Given a user token, swap
        in the token of the Page whose Instagram account is ours (a Page token passes through)."""
        try:
            r = requests.get(f"{self.base}/me/accounts", params={
                "fields": "id,name,access_token,instagram_business_account",
                "access_token": self.token}, timeout=30)
            pages = r.json().get("data", []) if r.status_code < 400 else []
        except Exception:  # noqa: BLE001
            pages = []
        page = next((p for p in pages
                     if (p.get("instagram_business_account") or {}).get("id") == str(self.uid)), None) \
            or (pages[0] if len(pages) == 1 else None)
        if page and page.get("access_token"):
            self.token = page["access_token"]
            log.info("Instagram: using Page token of %s", page.get("name"))

    def _check(self, r: requests.Response, what: str) -> dict:
        if r.status_code >= 400:
            raise RuntimeError(f"Instagram {what} {r.status_code}: {r.text[:400]}")
        return r.json()

    def publish_reel(self, path: Path, caption: str, share_to_feed: bool = True,
                     timeout_s: int = 900, trial: str | None = None,
                     collaborators: list[str] | None = None) -> dict:
        """trial = 'SS_PERFORMANCE' posts a Trial Reel: shown to non-followers first and moved to
        the profile automatically if it performs (MANUAL = you graduate it in the app)."""
        data = {"media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
                "share_to_feed": str(share_to_feed).lower(), "access_token": self.token}
        if collaborators:                      # Collab invite: the Reel shows on their profile too once accepted
            data["collaborators"] = json.dumps([c.lstrip("@") for c in collaborators][:3])
        if trial:
            data["trial_params"] = json.dumps({"graduation_strategy": trial})
            data.pop("share_to_feed")          # trial reels don't go to the feed/grid
        path = ig_ready(Path(path))
        size = os.path.getsize(path)
        for attempt in range(3):   # rupload sometimes answers ProcessingFailedError: new container + retry
            try:
                c = self._check(requests.post(f"{self.base}/{self.uid}/media", data=data, timeout=60), "container")
            except RuntimeError as e:
                if "collaborators" in data:
                    log.warning("Collab invite refused (%s) — posting without collaborators", e)
                    data.pop("collaborators")
                elif "trial_params" in data:
                    log.warning("Trial Reel not available for this account (%s) — posting a normal Reel", e)
                    data.pop("trial_params")
                    data["share_to_feed"] = str(share_to_feed).lower()
                else:
                    raise
                c = self._check(requests.post(f"{self.base}/{self.uid}/media", data=data, timeout=60), "container")
            cid = c["id"]
            upload_uri = c.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{self.v}/{cid}"
            time.sleep(15)   # Instagram needs a moment after creating the container
            try:
                with open(path, "rb") as f:
                    self._check(requests.post(upload_uri, data=f, timeout=1800, headers={
                        "Authorization": f"OAuth {self.token}", "offset": "0",
                        "file_size": str(size)}), "upload")
                break
            except RuntimeError as e:
                if "ProcessingFailedError" not in str(e) or attempt == 2:
                    raise
                log.warning("Instagram upload hiccup (attempt %d) — retrying with a new container", attempt + 1)
                time.sleep(20 * (attempt + 1))
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            st = self._check(requests.get(f"{self.base}/{cid}", params={
                "fields": "status_code,status", "access_token": self.token}, timeout=30), "status")
            code = st.get("status_code")
            if code == "FINISHED":
                break
            if code in ("ERROR", "EXPIRED"):
                raise RuntimeError(f"Instagram processing {code}: {st.get('status')}")
            time.sleep(10)
        else:
            raise RuntimeError("Instagram processing timed out")
        pub = self._check(requests.post(f"{self.base}/{self.uid}/media_publish", data={
            "creation_id": cid, "access_token": self.token}, timeout=60), "publish")
        mid = pub["id"]
        link = ""
        try:
            link = self._check(requests.get(f"{self.base}/{mid}", params={
                "fields": "permalink", "access_token": self.token}, timeout=30), "permalink").get("permalink", "")
        except Exception:  # noqa: BLE001
            pass
        return {"id": mid, "url": link}

    def insights(self, media_id: str) -> dict:
        out = {}
        try:
            r = requests.get(f"{self.base}/{media_id}/insights", params={
                "metric": "views,reach,likes,comments,shares,saved", "access_token": self.token},
                timeout=30)
            for m in self._check(r, "insights").get("data", []):
                vals = m.get("values") or [{}]
                out[m["name"]] = vals[0].get("value", m.get("total_value", {}).get("value", 0))
        except Exception as e:  # noqa: BLE001
            log.warning("IG insights failed for %s: %s", media_id, e)
        try:   # watch time is a Reels-only metric: asked separately so a refusal can't drop the rest
            r = requests.get(f"{self.base}/{media_id}/insights", params={
                "metric": "ig_reels_avg_watch_time,ig_reels_video_view_total_time",
                "access_token": self.token}, timeout=30)
            for m in self._check(r, "watch time").get("data", []):
                vals = m.get("values") or [{}]
                out[m["name"]] = vals[0].get("value", m.get("total_value", {}).get("value", 0))
        except Exception as e:  # noqa: BLE001
            log.info("IG watch time not available for %s: %s", media_id, e)
        return out

    def publish_limit(self) -> dict:
        r = requests.get(f"{self.base}/{self.uid}/content_publishing_limit", params={
            "fields": "quota_usage,config", "access_token": self.token}, timeout=30)
        return self._check(r, "limit")
