"""Sound effects. Uses your own files in assets/sfx/ if present (whoosh*.wav, pop*.wav,
riser*.wav), otherwise synthesises clean defaults once and caches them."""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path

from .config import ROOT

SFX_DIR = ROOT / "assets" / "sfx"
SR = 48000


def _write(path: Path, left: list[float], right: list[float]) -> None:
    peak = max(1e-9, max(max(map(abs, left)), max(map(abs, right))))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        frames = bytearray()
        for l, r in zip(left, right):
            frames += struct.pack("<hh", int(l / peak * 0.8 * 32767), int(r / peak * 0.8 * 32767))
        w.writeframes(bytes(frames))


def _whoosh(path: Path, secs: float = 0.75, seed: int = 0) -> None:
    rnd = random.Random(seed)
    n = int(SR * secs)
    left, right = [], []
    lp1 = lp2 = 0.0
    for i in range(n):
        x = i / n
        # swell up then fall off; filter opens as it passes the listener
        env = (math.sin(math.pi * min(1, x / 0.65) / 2) ** 2) * (1 - max(0, (x - 0.65) / 0.35)) ** 1.6
        cutoff = 300 + 5200 * math.sin(math.pi * x) ** 2
        a = 1 - math.exp(-2 * math.pi * cutoff / SR)
        noise = rnd.uniform(-1, 1)
        lp1 += a * (noise - lp1)
        lp2 += a * (lp1 - lp2)
        s = lp2 * env
        pan = 0.5 + 0.45 * math.sin(math.pi * (x - 0.5))  # sweep left → right
        left.append(s * (1 - pan))
        right.append(s * pan)
    _write(path, left, right)


def _pop(path: Path, secs: float = 0.18) -> None:
    n = int(SR * secs)
    out = []
    for i in range(n):
        t = i / SR
        f = 900 * math.exp(-t * 18) + 180
        out.append(math.sin(2 * math.pi * f * t) * math.exp(-t * 28))
    _write(path, out, out)


def _riser(path: Path, secs: float = 1.2) -> None:
    rnd = random.Random(7)
    n = int(SR * secs)
    left, right, lp = [], [], 0.0
    for i in range(n):
        x = i / n
        cutoff = 200 + 7000 * x ** 2
        a = 1 - math.exp(-2 * math.pi * cutoff / SR)
        lp += a * (rnd.uniform(-1, 1) - lp)
        tone = math.sin(2 * math.pi * (220 + 440 * x ** 2) * i / SR) * 0.35
        s = (lp + tone) * (x ** 1.5) * (1 - max(0, (x - 0.92) / 0.08))
        left.append(s)
        right.append(s)
    _write(path, left, right)


def _impact(path: Path, secs: float = 0.7) -> None:
    """Cinematic sub-boom + short noise transient: a 'hit' that lands on frame one."""
    rnd = random.Random(3)
    n = int(SR * secs)
    out, lp = [], 0.0
    for i in range(n):
        t = i / SR
        f = 38 + 90 * math.exp(-t * 14)
        boom = math.sin(2 * math.pi * f * t) * math.exp(-t * 5.5)
        lp += 0.35 * (rnd.uniform(-1, 1) - lp)
        click = lp * math.exp(-t * 60) * 0.6
        out.append(boom + click)
    _write(path, out, out)


def get(kind: str) -> list[Path]:
    """Return available files for a kind ('whoosh', 'pop', 'riser', 'impact')."""
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    user = sorted(p for p in SFX_DIR.glob(f"{kind}*") if p.suffix.lower() in {".wav", ".mp3"}
                  and not p.name.startswith("_gen_"))
    if user:
        return user
    gen = SFX_DIR / f"_gen_{kind}.wav"
    if kind == "whoosh":
        gens = [SFX_DIR / f"_gen_whoosh{i}.wav" for i in range(3)]
        for i, p in enumerate(gens):
            if not p.exists():
                _whoosh(p, secs=0.65 + 0.1 * i, seed=i)
        return gens
    if not gen.exists():
        {"pop": _pop, "riser": _riser, "impact": _impact}[kind](gen)
    return [gen]
