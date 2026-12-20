"""Configuration + secrets loading."""
from __future__ import annotations

import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (no extra dependency). Existing env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


class Config(dict):
    """dict with attribute-style access for nested sections."""

    def __getattr__(self, item):
        try:
            val = self[item]
        except KeyError as e:
            raise AttributeError(item) from e
        return Config(val) if isinstance(val, dict) else val


def load_config(path: str | Path | None = None) -> Config:
    _load_dotenv(ROOT / ".env")
    # AUTOPILOT_CONFIG lets a second channel run from the same code (e.g. config_us.yaml)
    path = Path(path) if path else ROOT / os.environ.get("AUTOPILOT_CONFIG", "config.yaml")
    with open(path, encoding="utf-8") as f:
        cfg = Config(yaml.safe_load(f))
    for key in ("output_dir", "data_dir"):
        p = ROOT / cfg["paths"][key]
        p.mkdir(parents=True, exist_ok=True)
        cfg["paths"][key] = str(p)
    return cfg


def secret(name: str, required: bool = True) -> str | None:
    val = os.environ.get(name, "").strip()
    if not val and required:
        raise RuntimeError(
            f"Missing secret {name}. Add it to .env (local) or GitHub → Settings → "
            f"Secrets and variables → Actions."
        )
    return val or None


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def for_platform(cfg: Config, platform: str | None) -> Config:
    """Return the config for one engine ('youtube' / 'instagram'), or the shared one."""
    if not platform or platform == "both":
        c = Config(dict(cfg))
        c["platform"] = "both"
        return c
    engines = cfg.get("platforms") or {}
    if platform not in engines:
        raise SystemExit(f"No 'platforms.{platform}' section in the config")
    base = dict(cfg)
    parent = engines[platform].get("extends")
    if parent:                                   # e.g. english = youtube engine + its overrides
        base = _merge(base, engines[parent])
    c = Config(_merge(base, engines[platform]))
    c["platform"] = platform
    return c
