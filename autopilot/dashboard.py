"""Static HTML tracker dashboard (no external dependencies)."""
from __future__ import annotations

import html
from collections import defaultdict
from pathlib import Path

from .tracker import Tracker


def _n(x) -> str:
    try:
        x = int(x)
    except (TypeError, ValueError):
        return "–"
    return f"{x/1e6:.1f}M" if x >= 1e6 else f"{x/1e3:.1f}K" if x >= 1e4 else f"{x:,}"


def build(tracker: Tracker, out: Path, channel: str) -> Path:
    posts = tracker.posts(1000)
    latest = tracker.latest_stats()
    total = len(posts)
    ok = sum(p["status"] == "posted" for p in posts)
    partial = sum(p["status"] == "partial" for p in posts)
    failed = sum(p["status"] == "failed" for p in posts)
    yt_views = sum((latest.get((p["id"], "youtube")) or {"views": 0})["views"] or 0 for p in posts)
    ig_views = sum((latest.get((p["id"], "instagram")) or {"views": 0})["views"] or 0 for p in posts)

    by_fmt = defaultdict(lambda: [0, 0])
    by_day = defaultdict(int)
    for p in posts:
        v = sum(((latest.get((p["id"], pl)) or {"views": 0})["views"] or 0) for pl in ("youtube", "instagram"))
        by_fmt[p["format"] or p["kind"]][0] += v
        by_fmt[p["format"] or p["kind"]][1] += 1
        by_day[(p["created_at"] or "")[:10]] += v
    fmt_rows = sorted(((k, s // max(c, 1), c) for k, (s, c) in by_fmt.items()), key=lambda r: -r[1])
    days = sorted(by_day.items())[-30:]
    peak = max([v for _, v in days] or [1]) or 1
    bars = "".join(
        f'<div class="bar" title="{d}: {v:,} views"><span style="height:{max(2, int(v / peak * 100))}%"></span><em>{d[5:]}</em></div>'
        for d, v in days)

    def row(p):
        y, i = latest.get((p["id"], "youtube")), latest.get((p["id"], "instagram"))
        yt = f'<a href="{p["yt_url"]}" target="_blank">▶ {_n(y["views"]) if y else "open"}</a>' if p["yt_url"] else "–"
        ig = f'<a href="{p["ig_url"]}" target="_blank">◎ {_n(i["views"]) if i else "open"}</a>' if p["ig_url"] else ("posted" if p["ig_id"] else "–")
        err = f'<div class="err">{html.escape((p["error"] or "")[:160])}</div>' if p["error"] else ""
        return (f'<tr><td>{(p["created_at"] or "")[:16].replace("T", " ")}</td>'
                f'<td><span class="pill {p["status"]}">{p["status"]}</span></td>'
                f'<td>{html.escape((p["platform"] or "") + " · " + (p["format"] or p["kind"] or ""))}</td>'
                f'<td class="t">{html.escape(p["title"] or p["topic"] or "")}{err}</td>'
                f'<td>{p["duration"] or "–"}s</td><td>{yt}</td><td>{ig}</td></tr>')

    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(channel)} — Autopilot Tracker</title>
<style>
:root{{--bg:#0d0f14;--card:#161a22;--line:#252b36;--fg:#e9edf3;--mut:#8a93a3;--ok:#3ddc97;--warn:#ffb547;--bad:#ff5d6c;--acc:#7c9cff}}
*{{box-sizing:border-box}}body{{margin:0;font:14px/1.5 -apple-system,Segoe UI,Inter,sans-serif;background:var(--bg);color:var(--fg)}}
main{{max-width:1100px;margin:auto;padding:24px 16px 60px}}h1{{font-size:22px;margin:0 0 4px}}.sub{{color:var(--mut);margin-bottom:20px}}
.kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}}
.k{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px}}.k b{{display:block;font-size:24px}}.k span{{color:var(--mut);font-size:12px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:18px;overflow-x:auto}}
h2{{font-size:15px;margin:0 0 12px}}.chart{{display:flex;align-items:flex-end;gap:4px;height:140px}}
.bar{{flex:1;height:100%;display:flex;flex-direction:column;justify-content:flex-end;align-items:center}}
.bar span{{width:100%;background:linear-gradient(var(--acc),#4a64d8);border-radius:4px 4px 0 0}}.bar em{{font-size:9px;color:var(--mut);font-style:normal;margin-top:4px}}
table{{width:100%;border-collapse:collapse}}th,td{{text-align:left;padding:9px 8px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{color:var(--mut);font-weight:500;font-size:12px}}td.t{{min-width:260px}}a{{color:var(--acc);text-decoration:none}}
.pill{{padding:2px 8px;border-radius:99px;font-size:11px;background:#2a3040}}.posted{{background:#173d2e;color:var(--ok)}}
.partial{{background:#3d3117;color:var(--warn)}}.failed{{background:#3d1720;color:var(--bad)}}.err{{color:var(--bad);font-size:11px;margin-top:3px}}
</style></head><body><main>
<h1>{html.escape(channel)} · Autopilot Tracker</h1>
<div class="sub">Auto-updated after every daily run. Views refresh each run.</div>
<div class="kpis">
<div class="k"><b>{total}</b><span>videos created</span></div>
<div class="k"><b style="color:var(--ok)">{ok}</b><span>posted to all platforms</span></div>
<div class="k"><b style="color:var(--warn)">{partial}</b><span>partial (one platform)</span></div>
<div class="k"><b style="color:var(--bad)">{failed}</b><span>failed</span></div>
<div class="k"><b>{_n(yt_views)}</b><span>YouTube views</span></div>
<div class="k"><b>{_n(ig_views)}</b><span>Instagram views</span></div>
</div>
<div class="card"><h2>Views by publish day (last 30 days of posts)</h2><div class="chart">{bars or '<span style="color:var(--mut)">No data yet</span>'}</div></div>
<div class="card"><h2>Which formats perform best (avg views per video)</h2><table><tr><th>Format</th><th>Avg views</th><th>Videos</th></tr>
{''.join(f'<tr><td>{html.escape(f or "")}</td><td>{_n(a)}</td><td>{c}</td></tr>' for f, a, c in fmt_rows) or '<tr><td colspan=3>No data yet</td></tr>'}</table></div>
<div class="card"><h2>All videos</h2><table><tr><th>Created (UTC)</th><th>Status</th><th>Engine · format</th><th>Title</th><th>Length</th><th>YouTube</th><th>Instagram</th></tr>
{''.join(row(p) for p in posts) or '<tr><td colspan=7>No runs yet</td></tr>'}</table></div>
</main></body></html>"""
    out.write_text(page, encoding="utf-8")
    return out
