"""Ventures scheduler — GitHub Actions calls this every 2 hours.

  python -m ventures                 # run whatever is due now
  python -m ventures deals --dry-run # run one venture now without posting
  tasks: deals | pinterest | x | newsletter | stock | report
"""
from __future__ import annotations

import argparse
import logging
import sys
import traceback
from datetime import timedelta

from . import newsletter, pinterest, regional_deals, stock_images, telegram_deals, x_poster
from .core import State, load_cfg, notify, now_ist

log = logging.getLogger("ventures")
TASKS = {"deals": telegram_deals.run, "regional_deals": regional_deals.run, "pinterest": pinterest.run, "x": x_poster.run,
         "newsletter": newsletter.run, "stock": stock_images.run}
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def due_slot(times: list[int], days: list[str] | None = None) -> str | None:
    """Latest scheduled IST time (hour) that has passed within the last 26 h, as an id."""
    now = now_ist()
    for back in range(0, 27):
        t = now - timedelta(hours=back)
        if t.hour in times and (not days or DAYS[t.weekday()] in days):
            return t.strftime("%Y-%m-%d@%H")
    return None


def weekly_report(cfg: dict, dry: bool = False) -> int:
    today = now_ist().date()
    days = [(today - timedelta(days=i)).isoformat() for i in range(7)]
    lines = ["📊 Weekly autopilot report"]
    for name, label in (("telegram_deals", "Telegram deals posted"), ("pinterest", "Pins published"),
                        ("x_poster", "X posts"), ("newsletter", "Newsletter issues"),
                        ("stock_images", "Stock uploads")):
        st = State(name)
        n = sum(st.d["counts"].get(d, 0) for d in days)
        lines.append(f"• {label}: {n}")
    lines += ["", "Earnings live in each dashboard: Amazon Associates (IN + US), Flipkart Affiliate, "
              "Pinterest Analytics, X Creator Studio, Adobe Stock. Anything at 0 for a week = check the "
              "Actions log or reply to the alert above."]
    msg = "\n".join(lines)
    if dry:
        log.info("[dry] %s", msg)
    else:
        notify(msg)
    return 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task", nargs="?", default="auto", choices=["auto", "report", *TASKS])
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_cfg()
    sched = cfg.get("schedule", {})
    sch = State("scheduler")

    if a.task != "auto":
        jobs = [(a.task, None)]
    else:
        jobs = [("deals", "always"), ("regional_deals", "always")]
        for name in ("pinterest", "x", "newsletter", "stock", "report"):
            s = sched.get(name) or {}
            slot = due_slot(s.get("hours_ist", []), s.get("days"))
            if slot and sch.get(f"last_{name}") != slot:
                jobs.append((name, slot))

    failed = False
    for name, slot in jobs:
        fn = weekly_report if name == "report" else TASKS[name]
        try:
            n = fn(cfg, dry=a.dry_run)
            log.info("%s: done (%s)", name, n)
        except Exception as e:  # noqa: BLE001
            failed = True
            log.error("%s failed:\n%s", name, traceback.format_exc())
            key = f"err_{name}_{now_ist():%Y-%m-%d}"
            if not a.dry_run and not sch.get(key):
                notify(f"❌ {name} failed: {str(e)[:600]}\n(Actions → Ventures autopilot → latest run for details. "
                       "I'll keep retrying on schedule; you get this alert once a day max.)")
                sch.set(key, True)
        if slot and slot != "always" and not a.dry_run:
            sch.set(f"last_{name}", slot)   # failed slots aren't retried until next slot; alert sent
    if not a.dry_run:
        # drop old error flags
        keep = {k: v for k, v in sch.d.items() if not k.startswith("err_") or k.endswith(f"{now_ist():%Y-%m-%d}")}
        sch.d = keep
        sch.save()
    sys.exit(1 if failed and a.task != "auto" else 0)


if __name__ == "__main__":
    main()
