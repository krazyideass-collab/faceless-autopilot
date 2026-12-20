"""SQLite tracker: every run, script, upload and performance snapshot."""
from __future__ import annotations

import csv
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, kind TEXT, format TEXT, topic TEXT, trend_used TEXT,
  title TEXT, voice TEXT, theme TEXT, music TEXT, duration REAL,
  status TEXT, error TEXT, video_file TEXT, script_json TEXT,
  yt_id TEXT, yt_url TEXT, ig_id TEXT, ig_url TEXT
);
CREATE TABLE IF NOT EXISTS stats (
  post_id INTEGER, platform TEXT, fetched_at TEXT,
  views INTEGER, likes INTEGER, comments INTEGER, extra TEXT
);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Tracker:
    def __init__(self, data_dir: str):
        self.path = Path(data_dir) / "tracker.db"
        self.db = sqlite3.connect(self.path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(posts)")}
        for col in ("platform", "fb_id", "fb_url"):
            if col not in cols:
                self.db.execute(f"ALTER TABLE posts ADD COLUMN {col} TEXT")
        self.db.commit()
        self.platform = None   # set by the runner; scopes topic/format rotation per engine

    def update(self, post_id: int, **fields) -> None:
        if "script_json" in fields and not isinstance(fields["script_json"], str):
            fields["script_json"] = json.dumps(fields["script_json"], ensure_ascii=False)
        sets = ",".join(f"{k}=?" for k in fields)
        self.db.execute(f"UPDATE posts SET {sets} WHERE id=?", [*fields.values(), post_id])
        self.db.commit()

    def _scope(self) -> tuple[str, list]:
        if self.platform == "english":            # 2-week plan engine: remember EN topics too
            return " AND platform IN (?,?,?)", ["english", "youtube", "instagram"]
        if self.platform and self.platform != "both":
            return " AND platform=?", [self.platform]
        return "", []

    def new_post(self, **fields) -> int:
        fields.setdefault("platform", self.platform or "both")
        fields.setdefault("created_at", now())
        fields.setdefault("status", "started")
        cols = ",".join(fields)
        cur = self.db.execute(f"INSERT INTO posts ({cols}) VALUES ({','.join('?'*len(fields))})",
                              list(fields.values()))
        self.db.commit()
        return cur.lastrowid

    def recent_topics(self, n: int = 60) -> list[str]:
        where, args = self._scope()
        rows = self.db.execute("SELECT topic FROM posts WHERE topic IS NOT NULL" + where +
                               " ORDER BY id DESC LIMIT ?", (*args, n))
        return [r[0] for r in rows]

    def recent_music(self, n: int = 5) -> list[str]:
        rows = self.db.execute("SELECT music FROM posts WHERE music IS NOT NULL "
                               "ORDER BY id DESC LIMIT ?", (n,))
        return [r[0] for r in rows]

    def count(self, kind: str) -> int:
        where, args = self._scope()
        return self.db.execute("SELECT COUNT(*) FROM posts WHERE kind=?" + where,
                               (kind, *args)).fetchone()[0]

    def posts(self, limit: int = 500) -> list[sqlite3.Row]:
        return list(self.db.execute("SELECT * FROM posts ORDER BY id DESC LIMIT ?", (limit,)))

    def add_stats(self, post_id: int, platform: str, views=0, likes=0, comments=0, extra=None):
        self.db.execute("INSERT INTO stats VALUES (?,?,?,?,?,?,?)",
                        (post_id, platform, now(), views, likes, comments,
                         json.dumps(extra or {})))
        self.db.commit()

    def latest_stats(self) -> dict[tuple[int, str], sqlite3.Row]:
        rows = self.db.execute("""SELECT s.* FROM stats s JOIN (
              SELECT post_id, platform, MAX(fetched_at) m FROM stats GROUP BY post_id, platform
            ) t ON s.post_id=t.post_id AND s.platform=t.platform AND s.fetched_at=t.m""")
        return {(r["post_id"], r["platform"]): r for r in rows}

    def export_csv(self, out: Path) -> Path:
        latest = self.latest_stats()
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "created_at", "platform", "kind", "format", "topic", "title", "status",
                        "duration_s", "yt_url", "yt_views", "yt_likes", "ig_url", "ig_views",
                        "ig_likes", "error"])
            for p in self.posts(10000):
                y, i = latest.get((p["id"], "youtube")), latest.get((p["id"], "instagram"))
                w.writerow([p["id"], p["created_at"], p["platform"], p["kind"], p["format"], p["topic"],
                            p["title"], p["status"], p["duration"], p["yt_url"],
                            y["views"] if y else "", y["likes"] if y else "", p["ig_url"],
                            i["views"] if i else "", i["likes"] if i else "", p["error"]])
        return out

    def format_scores(self, days: int = 45) -> dict[str, list[float]]:
        """Per format (this engine only): list of engagement scores of posts with stats.
        Shares/sends weigh most, then comments, then likes, then views (log-scaled)."""
        import json as _json
        import math
        scope, args = self._scope()
        rows = self.db.execute(
            "SELECT id, format FROM posts WHERE kind='short' AND status IN ('posted','partial')"
            f" AND created_at >= datetime('now', ?){scope}", [f"-{days} days"] + args).fetchall()
        latest = self.latest_stats()
        out: dict[str, list[float]] = {}
        for r in rows:
            sc, seen = 0.0, False
            for plat in ("youtube", "instagram", "facebook"):
                s = latest.get((r["id"], plat))
                if not s:
                    continue
                seen = True
                try:
                    extra = _json.loads(s["extra"] or "{}")
                except Exception:  # noqa: BLE001
                    extra = {}
                shares = int(extra.get("shares") or 0) + int(extra.get("saved") or 0)
                sc += math.log1p((s["views"] or 0) + 3 * (s["likes"] or 0)
                                 + 8 * (s["comments"] or 0) + 15 * shares)
            if seen:
                out.setdefault(r["format"], []).append(sc)
        return out

    def last_format(self) -> str | None:
        scope, args = self._scope()
        row = self.db.execute(f"SELECT format FROM posts WHERE kind='short'{scope} ORDER BY id DESC LIMIT 1",
                              args).fetchone()
        return row["format"] if row else None

    def posted_today(self, kind: str = "short", tz: str = "Asia/Kolkata") -> int:
        """Posts of this engine already published today (local date), so a late scheduled run
        and a manual run never double-post."""
        from datetime import datetime
        from zoneinfo import ZoneInfo
        where, args = self._scope()
        today = datetime.now(ZoneInfo(tz)).date()
        n = 0
        for (ts,) in self.db.execute("SELECT created_at FROM posts WHERE kind=? AND status IN "
                                     "('posted','partial')" + where, (kind, *args)):
            try:
                if datetime.fromisoformat(ts).astimezone(ZoneInfo(tz)).date() == today:
                    n += 1
            except Exception:  # noqa: BLE001
                pass
        return n
