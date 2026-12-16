"""Compose the channel's own royalty-free background beds (Own work, no Content ID risk).

Every track is a seamless loop (notes and reverb tails wrap around), so ffmpeg's
-stream_loop never clicks under a long video.

    python3 tools/compose_music.py            # writes assets/music/*.mp3 + credits rows
"""
from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve

SR = 44100
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "music"
MIN_SECONDS = 66

MAJ, MIN, MAJ7, MIN7, SUS2, ADD9 = (0, 4, 7), (0, 3, 7), (0, 4, 7, 11), (0, 3, 7, 10), (0, 2, 7), (0, 4, 7, 14)


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


class Loop:
    def __init__(self, seconds):
        self.n = int(seconds * SR)
        self.buf = np.zeros((2, self.n))

    def add(self, sig, t, pan=0.0, gain=1.0):
        """Add mono sig at time t (s), wrapping past the loop end."""
        start = int(t * SR) % self.n
        l, r = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
        sig = sig * gain
        pos = 0
        while pos < len(sig):
            s = (start + pos) % self.n
            k = min(len(sig) - pos, self.n - s)
            self.buf[0, s:s + k] += sig[pos:pos + k] * l
            self.buf[1, s:s + k] += sig[pos:pos + k] * r
            pos += k


# ───────────── instruments (all additive, so no aliasing) ─────────────
def tvec(dur):
    return np.arange(int(dur * SR)) / SR


def env_adsr(t, dur, a, r):
    e = np.minimum(1, t / max(a, 1e-3))
    tail = np.clip((dur + r - t) / r, 0, 1)
    return e * tail


def pad(m, dur, rng, bright=6, a=1.4, r=1.8):
    t = tvec(dur + r)
    out = np.zeros_like(t)
    for det in (-0.07, 0.07):
        f = hz(m + det)
        for n in range(1, bright + 1):
            if f * n > 9000:
                break
            out += np.sin(2 * np.pi * f * n * t + rng.uniform(0, 6.28)) / n ** 1.6
    lfo = 1 + 0.06 * np.sin(2 * np.pi * rng.uniform(0.1, 0.25) * t + rng.uniform(0, 6))
    return out * env_adsr(t, dur, a, r) * lfo * 0.22


def pluck(m, dur=1.8, hard=1.0):
    t = tvec(dur)
    f = hz(m)
    out = np.zeros_like(t)
    for n in range(1, 8):
        if f * n > 10000:
            break
        out += np.sin(2 * np.pi * f * n * t) * np.exp(-t * (2.2 + 1.8 * n * hard)) / n ** 1.1
    return out * np.minimum(1, t / 0.004) * 0.5


def marimba(m, dur=1.0):
    t = tvec(dur)
    f = hz(m)
    out = (np.sin(2 * np.pi * f * t) * np.exp(-t * 5)
           + 0.35 * np.sin(2 * np.pi * f * 3.93 * t) * np.exp(-t * 18)
           + 0.12 * np.sin(2 * np.pi * f * 9.2 * t) * np.exp(-t * 40))
    return out * np.minimum(1, t / 0.002) * 0.5


def bell(m, dur=3.5):
    t = tvec(dur)
    f = hz(m)
    out = sum(a * np.sin(2 * np.pi * f * p * t) * np.exp(-t * d)
              for p, a, d in ((1, 1, 1.1), (2.76, .45, 2.2), (5.4, .25, 3.5), (8.93, .12, 5)))
    return out * np.minimum(1, t / 0.003) * 0.32


def bass(m, dur, short=False):
    t = tvec(dur + 0.15)
    f = hz(m)
    out = np.sin(2 * np.pi * f * t) + 0.3 * np.sin(4 * np.pi * f * t) + 0.08 * np.sin(6 * np.pi * f * t)
    e = np.exp(-t * (6 if short else 0.6)) * env_adsr(t, dur, 0.01, 0.15)
    return out * e * 0.45


def pulse(m, dur):
    """Staccato low strings-ish ostinato."""
    t = tvec(dur)
    f = hz(m)
    out = sum(np.sin(2 * np.pi * f * n * t) / n for n in range(1, 9))
    return out * env_adsr(t, dur * 0.7, 0.012, dur * 0.3) * np.exp(-t * 4) * 0.22


def kick(soft=1.0):
    t = tvec(0.45)
    ph = 2 * np.pi * np.cumsum(45 + 90 * np.exp(-t * 28)) / SR
    return np.sin(ph) * np.exp(-t * 9) * 0.8 * soft


def taiko():
    t = tvec(1.2)
    ph = 2 * np.pi * np.cumsum(55 + 40 * np.exp(-t * 15)) / SR
    noise = np.random.default_rng(3).normal(0, 1, len(t)) * np.exp(-t * 30) * 0.15
    return (np.sin(ph) * np.exp(-t * 3.5) + noise) * 0.7


def hat(rng, dur=0.07):
    t = tvec(dur)
    n = rng.normal(0, 1, len(t))
    n = np.diff(n, prepend=0)  # crude high-pass
    return n * np.exp(-t * 70) * 0.05


def reverb(buf, seconds=2.6, wet=0.3, seed=7):
    """Circular convolution reverb → the loop stays seamless."""
    rng = np.random.default_rng(seed)
    n = buf.shape[1]
    t = tvec(seconds)
    out = np.empty_like(buf)
    for ch in range(2):
        ir = rng.normal(0, 1, len(t)) * np.exp(-t * 6.9 / seconds)
        ir = np.convolve(ir, np.ones(6) / 6, mode="same")  # darker tail
        ir /= np.sqrt(np.sum(ir ** 2))
        y = fftconvolve(buf[ch], ir)
        wrapped = y[:n].copy()
        tail = y[n:]
        wrapped[:len(tail)] += tail
        out[ch] = buf[ch] * (1 - wet) + wrapped * wet
    return out


# ───────────── composition ─────────────
TRACKS = [
    # file, title, mood, bpm, key(midi), progression[(offset, quality)], style
    ("calm_horizon", "Calm Horizon", "calm", 72, 60, [(0, MAJ7), (9, MIN7), (5, MAJ7), (7, SUS2)], "calm"),
    ("still_water", "Still Water", "calm", 68, 62, [(0, ADD9), (5, MAJ7), (9, MIN7), (5, MAJ)], "calm"),
    ("open_question", "Open Question", "curious", 96, 62, [(0, MIN7), (5, MAJ7), (3, MAJ7), (10, MAJ)], "curious"),
    ("small_wonders", "Small Wonders", "curious", 100, 65, [(0, MAJ7), (2, MIN7), (9, MIN7), (7, SUS2)], "curious"),
    ("deep_signal", "Deep Signal", "mysterious", 70, 57, [(0, MIN), (8, MAJ), (5, MIN), (7, MAJ)], "mysterious"),
    ("dark_matter", "Dark Matter", "mysterious", 66, 55, [(0, MIN), (1, MAJ), (0, MIN), (8, MAJ)], "mysterious"),
    ("rising_empire", "Rising Empire", "epic", 92, 50, [(0, MIN), (8, MAJ), (3, MAJ), (10, MAJ)], "epic"),
    ("iron_will", "Iron Will", "epic", 88, 52, [(0, MIN), (10, MAJ), (8, MAJ), (7, MAJ)], "epic"),
    ("bright_side", "Bright Side", "upbeat", 118, 60, [(0, MAJ), (7, MAJ), (9, MIN), (5, MAJ)], "upbeat"),
    ("good_news", "Good News", "upbeat", 122, 64, [(0, ADD9), (9, MIN7), (5, MAJ7), (7, MAJ)], "upbeat"),
    ("pocket_robots", "Pocket Robots", "playful", 112, 67, [(0, MAJ), (5, MAJ), (7, MAJ), (0, MAJ)], "playful"),
    ("bouncy_atoms", "Bouncy Atoms", "playful", 108, 62, [(0, MAJ), (9, MIN), (2, MIN), (7, MAJ)], "playful"),
]

ARPS = {
    "curious": [[0, 2, 1, 2, 3, 2, 1, 2], [0, 1, 2, 3, 2, 1, 2, 1]],
    "upbeat": [[0, 1, 2, 1, 0, 2, 3, 2], [0, 2, 3, 2, 1, 2, 3, 1]],
    "playful": [[0, None, 2, 1, None, 3, 2, None], [0, 2, None, 1, 3, None, 2, 1]],
    "calm": [[0, None, 2, None, 1, None, 3, None]],
    "mysterious": [[3, None, None, None, None, 2, None, None]],
    "epic": [[0, None, None, None, 2, None, None, None]],
}


def compose(spec, seed):
    fname, title, mood, bpm, key, prog, style = spec
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    bar = 4 * beat
    bars_per_chord = 2 if bpm < 80 else 2
    cycle = len(prog) * bars_per_chord * bar
    cycles = int(np.ceil(MIN_SECONDS / cycle))
    loop = Loop(cycles * cycle)
    pad_gain = {"calm": 1.0, "mysterious": 1.0, "epic": 1.1, "curious": 0.6, "upbeat": 0.45, "playful": 0.4}[style]
    bright = {"mysterious": 4, "epic": 7, "calm": 5}.get(style, 6)

    for c in range(cycles):
        variant = ARPS[style][c % len(ARPS[style])]
        density = 0.75 + 0.25 * (c % 2)  # second pass fuller
        for i, (off, q) in enumerate(prog):
            t0 = (c * len(prog) + i) * bars_per_chord * bar
            seg = bars_per_chord * bar
            root = key + off
            if root > key + 7:
                root -= 12
            tones = [root + iv for iv in q]
            # pad
            for k, m in enumerate(tones[:4]):
                loop.add(pad(m, seg, rng, bright), t0, pan=(k - 1.5) * 0.35, gain=pad_gain)
            # bass
            b = root - 24 if root - 24 >= 33 else root - 12
            if style in ("calm", "mysterious"):
                loop.add(bass(b, seg), t0, gain=0.7)
            elif style == "epic":
                for s in range(bars_per_chord * 8):
                    loop.add(pulse(b + 12, beat / 2), t0 + s * beat / 2, pan=-0.15, gain=0.9 if s % 2 == 0 else 0.6)
                    loop.add(pulse(b + 24, beat / 2), t0 + s * beat / 2, pan=0.2, gain=0.45)
            else:
                step = beat if style != "playful" else beat * 2
                for s in range(int(seg / step)):
                    loop.add(bass(b + (12 if style == "upbeat" and s % 2 else 0), step * 0.9, short=True),
                             t0 + s * step, gain=0.6)
            # arpeggio / melodic layer
            arp_tones = [m + 12 for m in tones] + [tones[0] + 24]
            sixteenth = beat / 2
            for s in range(bars_per_chord * 8):
                idx = variant[s % len(variant)]
                if idx is None or rng.random() > density:
                    continue
                m = arp_tones[idx % len(arp_tones)]
                tt = t0 + s * sixteenth
                pan = rng.uniform(-0.4, 0.4)
                if style in ("curious", "upbeat"):
                    loop.add(pluck(m, hard=1.3), tt, pan, 0.55)
                elif style == "playful":
                    loop.add(marimba(m), tt, pan, 0.6)
                elif style == "calm":
                    loop.add(pluck(m, 2.6, hard=0.6), tt, pan, 0.5)
                elif style == "mysterious":
                    loop.add(bell(m + 12), tt, pan, 0.45)
                elif style == "epic":
                    loop.add(bell(m), tt, pan, 0.25)
            # sparkle accents
            if style in ("curious", "calm") and rng.random() < 0.5:
                loop.add(bell(tones[-1] + 24), t0 + bar * rng.integers(0, bars_per_chord) + beat * 3, rng.uniform(-.6, .6), 0.18)
            # drums
            for s in range(bars_per_chord * 4):
                tt = t0 + s * beat
                if style == "upbeat":
                    loop.add(kick(0.8), tt, gain=0.9)
                    loop.add(hat(rng), tt + beat / 2, 0.3, 1.0)
                elif style == "playful":
                    if s % 2 == 0:
                        loop.add(kick(0.6), tt, gain=0.8)
                    loop.add(hat(rng), tt + beat / 2, -0.3, 0.8)
                elif style == "epic":
                    if s % 4 in (0, 2) and c > 0 or (c == 0 and s % 8 == 0):
                        loop.add(taiko(), tt, gain=0.8 if s % 4 == 0 else 0.5)
                elif style == "curious" and c > 0:
                    loop.add(hat(rng, 0.05), tt + beat / 2, 0.4, 0.6)

    wet = {"calm": 0.38, "mysterious": 0.42, "epic": 0.3, "curious": 0.25, "upbeat": 0.18, "playful": 0.18}[style]
    out = reverb(loop.buf, 3.2 if style in ("mysterious", "epic", "calm") else 2.0, wet, seed + 11)
    out -= out.mean(axis=1, keepdims=True)
    rms = np.sqrt(np.mean(out ** 2))
    out *= 10 ** (-19 / 20) / rms
    out = np.tanh(out * 1.1) / np.tanh(1.1)  # gentle soft-limit
    peak = np.abs(out).max()
    if peak > 0.93:
        out *= 0.93 / peak
    return out, loop.n / SR


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    only = set(sys.argv[1:])
    for i, spec in enumerate(TRACKS):
        if only and spec[0] not in only:
            continue
        audio, secs = compose(spec, seed=100 + i)
        pcm = (audio.T * 32767).astype(np.int16).tobytes()
        dest = OUT / f"{spec[0]}.mp3"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(SR), "-ac", "2",
                        "-i", "-", "-c:a", "libmp3lame", "-b:a", "192k", str(dest)], input=pcm, check=True)
        rows.append((dest.name, spec[1], "Iron Agora", "Own work (original composition)", "", spec[2], "shorts"))
        print(f"{dest.name:24s} {spec[2]:10s} {secs:5.1f}s")
    credits = OUT / "credits.csv"
    existing = {}
    if credits.exists():
        with open(credits, newline="", encoding="utf-8") as f:
            existing = {r["file"]: r for r in csv.DictReader(f)}
    for r in rows:
        existing[r[0]] = dict(zip(["file", "title", "artist", "license", "attribution", "mood", "use"], r))
    with open(credits, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["file", "title", "artist", "license", "attribution", "mood", "use"])
        w.writeheader()
        w.writerows(existing.values())


if __name__ == "__main__":
    main()
