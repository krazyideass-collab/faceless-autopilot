"""Run a script on a free Kaggle GPU and fetch its output (Kaggle API, free account)."""
from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path

log = logging.getLogger("autopilot")


def _kaggle(*args: str) -> str:
    r = subprocess.run(["kaggle", *args], text=True, capture_output=True)
    if r.returncode:
        raise RuntimeError(f"kaggle {' '.join(args[:2])}: {r.stderr[-800:] or r.stdout[-800:]}")
    return r.stdout


def run_gpu_script(code: str, slug: str, out_dir: Path, timeout_min: int = 150) -> list[Path]:
    user = os.environ.get("KAGGLE_USERNAME")
    if not user or not os.environ.get("KAGGLE_KEY"):
        raise SystemExit("KAGGLE_USERNAME / KAGGLE_KEY secrets are missing")
    key = os.environ["KAGGLE_KEY"].strip()
    if key.startswith("KGAT_"):            # newer single-token style
        os.environ["KAGGLE_API_TOKEN"] = key
    subprocess.run(["pip", "install", "-q", "-U", "kaggle"], check=False)
    work = out_dir / f"_kaggle_{slug}"
    work.mkdir(parents=True, exist_ok=True)
    (work / "main.py").write_text(code)
    (work / "kernel-metadata.json").write_text(json.dumps({
        "id": f"{user}/{slug}", "title": slug, "code_file": "main.py", "language": "python",
        "kernel_type": "script", "is_private": True, "enable_gpu": True, "enable_internet": True,
        "dataset_sources": [], "competition_sources": [], "kernel_sources": []}))
    log.info("kaggle: %s", _kaggle("kernels", "push", "-p", str(work)).strip())
    t0 = time.time()
    status = ""
    while time.time() - t0 < timeout_min * 60:
        time.sleep(45)
        status = _kaggle("kernels", "status", f"{user}/{slug}").strip()
        log.info("kaggle status: %s", status)
        if any(s in status.lower() for s in ("complete", "error", "cancel")):
            break
    res = out_dir / f"kaggle_{slug}"
    res.mkdir(parents=True, exist_ok=True)
    try:
        _kaggle("kernels", "output", f"{user}/{slug}", "-p", str(res))
    except RuntimeError as e:
        log.warning("kaggle output: %s", e)
    for lg in res.glob("*.log"):
        log.info("kaggle log tail: %s", lg.read_text(errors="ignore")[-2500:])
    if "complete" not in status.lower():
        raise SystemExit(f"kaggle run ended: {status}")
    return sorted(res.iterdir())
