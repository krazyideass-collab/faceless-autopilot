"""Trend discovery: Google Trends daily RSS + YouTube most-popular chart.

Every source is optional — if one fails the others are used, and if all fail the
writer falls back to evergreen topics inside the niche.
"""
from __future__ import annotations

import logging
import xml.etree.ElementTree as ET

import requests

log = logging.getLogger(__name__)
UA = {"User-Agent": "Mozilla/5.0 (faceless-autopilot)"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def google_trends(region: str = "IN", limit: int = 20) -> list[dict]:
    url = f"https://trends.google.com/trending/rss?geo={region}"
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    out = []
    for item in root.iter("item"):
        entry = {"source": "google_trends", "title": "", "traffic": "", "context": []}
        for child in item:
            name = _local(child.tag)
            if name == "title":
                entry["title"] = (child.text or "").strip()
            elif name == "approx_traffic":
                entry["traffic"] = (child.text or "").strip()
            elif name == "news_item":
                for sub in child:
                    if _local(sub.tag) == "news_item_title" and sub.text:
                        entry["context"].append(sub.text.strip())
        if entry["title"]:
            entry["context"] = entry["context"][:2]
            out.append(entry)
        if len(out) >= limit:
            break
    return out


def youtube_popular(access_token: str | None, api_key: str | None,
                    region: str = "IN", limit: int = 25) -> list[dict]:
    params = {"part": "snippet,statistics", "chart": "mostPopular",
              "regionCode": region, "maxResults": limit}
    headers = dict(UA)
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    elif api_key:
        params["key"] = api_key
    else:
        return []
    r = requests.get("https://www.googleapis.com/youtube/v3/videos",
                     params=params, headers=headers, timeout=20)
    r.raise_for_status()
    out = []
    for v in r.json().get("items", []):
        sn = v.get("snippet", {})
        out.append({
            "source": "youtube_popular",
            "title": sn.get("title", ""),
            "traffic": v.get("statistics", {}).get("viewCount", ""),
            "context": [", ".join(sn.get("tags", [])[:6])],
        })
    return out


def collect(region: str, yt_access_token: str | None = None,
            yt_api_key: str | None = None) -> list[dict]:
    trends: list[dict] = []
    for name, fn in (
        ("google_trends", lambda: google_trends(region)),
        ("youtube_popular", lambda: youtube_popular(yt_access_token, yt_api_key, region)),
    ):
        try:
            got = fn()
            log.info("trends: %s → %d items", name, len(got))
            trends.extend(got)
        except Exception as e:  # noqa: BLE001 — sources are best-effort
            log.warning("trends: %s failed: %s", name, e)
    return trends
