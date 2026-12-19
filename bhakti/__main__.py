"""python -m bhakti daily | slot | approve <meldi|chamunda|both> | research | demo  [--deity X] [--dry-run]"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import approve, core, reel, research, writer

log = logging.getLogger("bhakti")


def daily(cfg, deities, dry: bool) -> int:
    today = core.now(cfg)
    date = today.strftime("%Y-%m-%d")
    out = Path(cfg.paths.output_dir) / date
    day_index = today.toordinal()
    try:
        core.ig_for_posting(cfg)        # learns the real @username before the end cards are drawn
        research.own_results(cfg)
    except Exception as e:  # noqa: BLE001
        log.warning("own results: %s", e)
    recent_music = [p.get("music") for p in core.read_json(core.data(cfg, "queue.json"), [])][-4:]
    items, failed = [], []
    for i, deity in enumerate(deities):
        try:
            winners = research.run(cfg, deity)
            script = writer.write(cfg, deity, winners, day_index)
            core.write_json(out / f"{deity}.json", script)
            hero = (day_index + i) % max(int(cfg.art.hero_every), 1) == 0
            res = reel.make(cfg, script, out, seed=day_index + i, recent_music=recent_music, hero=hero)
            recent_music.append(res["music"])
            items.append(approve.item_from(cfg, script, res, date))
        except Exception as e:  # noqa: BLE001
            log.exception("%s reel failed", deity)
            failed.append(f"{deity}: {str(e)[:200]}")
    if items:
        approve.enqueue(cfg, items, dry)
    if failed and not dry:
        core.tell_owner("⚠️ Bhakti reels: " + " | ".join(failed))
    return 0 if items else 1


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["daily", "slot", "approve", "research", "demo", "check"])
    ap.add_argument("which", nargs="?", default="both")
    ap.add_argument("--deity", default="both", choices=["both", *core.DEITIES])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--queue-dir", default="queue")
    a = ap.parse_args()
    cfg = core.load()
    deities = list(core.DEITIES) if a.deity == "both" else [a.deity]
    if a.cmd == "daily":
        return daily(cfg, deities, a.dry_run)
    if a.cmd == "research":
        for d in deities:
            print(json.dumps(research.run(cfg, d)[:5], ensure_ascii=False, indent=1))
        return 0
    if a.cmd == "approve":
        approve.approve(cfg, a.which)
        approve.publish_due(cfg, Path(a.queue_dir), a.dry_run)
        return 0
    if a.cmd == "slot":
        approve.read_taps(cfg)
        try:
            approve.keep_token_fresh(cfg)
        except Exception as e:  # noqa: BLE001
            log.warning("token refresh: %s", e)
        approve.publish_due(cfg, Path(a.queue_dir), a.dry_run)
        return 0
    if a.cmd == "check":   # verify the posting token without posting anything
        ig = core.ig_for_posting(cfg)
        if not ig:
            core.tell_owner("❌ Instagram check: BK_IG_ACCESS_TOKEN missing or not accepted.", cfg)
            return 1
        import requests
        r = requests.get(f"{ig.base}/{ig.uid}", timeout=30,
                         params={"fields": "username,followers_count,media_count", "access_token": ig.token})
        lim = {}
        try:
            lim = ig.publish_limit()
        except Exception as e:  # noqa: BLE001
            lim = {"error": str(e)[:200]}
        ok = r.status_code < 400 and "error" not in lim
        msg = (f"{'✅' if ok else '❌'} Instagram check: {r.status_code} {r.text[:200]}\npublishing limit: {str(lim)[:200]}")
        log.info(msg)
        core.tell_owner(msg, cfg)
        return 0 if ok else 1
    if a.cmd == "demo":
        out = Path(cfg.paths.output_dir) / "demo"
        for i, d in enumerate(deities):
            print(reel.make(cfg, writer.demo(d), out, seed=i, hero=False))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
