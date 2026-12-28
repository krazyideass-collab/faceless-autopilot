"""Score the hooks of recent saved scripts, and optionally rewrite the WEAK ones, without posting.

  python tools/hook_check.py --platform hindi --last 10            # score only (no keys needed)
  python tools/hook_check.py --platform english --last 10 --rewrite  # also rewrite WEAK hooks
                                                                     # (needs GEMINI_API_KEY)
Reads data/tracker.db, changes nothing in it, posts nothing. Prints one line per script:
post id | hook | score verdict | rewritten hook | new score verdict
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from autopilot import hooks, writer  # noqa: E402
from autopilot.config import for_platform, load_config  # noqa: E402


def saved_scripts(db: Path, platform: str, last: int) -> list[tuple[int, dict]]:
    con = sqlite3.connect(db)
    rows = con.execute("SELECT id, script_json FROM posts WHERE kind='short' AND platform=? "
                       "AND script_json IS NOT NULL ORDER BY id DESC", (platform,)).fetchall()
    out, seen = [], set()
    for pid, raw in rows:
        sc = json.loads(raw)
        if not sc.get("scenes") or sc.get("series_part") == 2 or "(Part 2)" in sc.get("title", ""):
            continue                     # part 2 opens on a recap line and is not checked
        hook = hooks.split_hook(sc)[0]
        if hook in seen:                 # re-made posts repeat the same script
            continue
        seen.add(hook)
        out.append((pid, sc))
        if len(out) >= last:
            break
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", default="english", help="engine name in config.yaml (english, hindi, ...)")
    ap.add_argument("--last", type=int, default=10)
    ap.add_argument("--rewrite", action="store_true", help="rewrite WEAK hooks with the script writer")
    ap.add_argument("--json", help="also write the results to this file")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    cfg = for_platform(load_config(), a.platform)
    llm = None
    if a.rewrite:
        llm = writer.LLM(cfg, os.environ.get("ANTHROPIC_API_KEY"), os.environ.get("GEMINI_API_KEY"),
                         [os.environ.get("GEMINI_API_KEY_2", "")])
    results = []
    for pid, sc in saved_scripts(Path(cfg.paths.data_dir) / "tracker.db", a.platform, a.last):
        if llm:
            hooks.improve(cfg, llm, sc)
        else:                            # score only: a stand-in that never rewrites
            hooks.improve(cfg, None, sc, rounds=0)
        results.append({"post": pid, "topic": sc.get("topic"), **sc["hook_check"]})
    print(f"\n{a.platform}: post | hook | score | rewritten hook | new score")
    print(hooks.report([(str(r["post"]), {"hook_check": r}) for r in results]))
    if a.json:
        Path(a.json).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
