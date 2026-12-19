"""Compose the bhakti channel's own devotional background beds (own work, no Content ID risk).

Instruments are synthesised from scratch: dhol (bass + tak), manjira, tanpura drone, bansuri,
harmonium and temple bells, in Indian pentatonic scales (Bhupali, Durga, Malkauns-like).

    python3 tools/compose_bhakti_music.py     # writes assets/music/bhakti/*.mp3 + credits.csv
"""
from __future__ import annotations

import csv
import subprocess
from pathlib import Path

import numpy as np
from scipy.signal import fftconvolve, butter, sosfilt

SR = 44100
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "assets" / "music" / "bhakti"


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def tv(d):
    return np.arange(int(d * SR)) / SR


class Track:
    def __init__(self, seconds):
        self.n = int(seconds * SR)
        self.b = np.zeros((2, self.n))

    def add(self, sig, t, pan=0.0, g=1.0):
        s = int(t * SR) % self.n
        l, r = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
        sig = sig * g
        pos = 0
        while pos < len(sig):               # wrap around so the bed loops seamlessly
            i = (s + pos) % self.n
            k = min(len(sig) - pos, self.n - i)
            self.b[0, i:i + k] += sig[pos:pos + k] * l
            self.b[1, i:i + k] += sig[pos:pos + k] * r
            pos += k


rng = np.random.default_rng(7)


def bp(x, lo, hi):
    return sosfilt(butter(2, [lo, hi], btype="band", fs=SR, output="sos"), x)


def dhol_bass(g=1.0):
    t = tv(0.45)
    f = 62 + 55 * np.exp(-t * 30)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return g * (np.sin(ph) * np.exp(-t * 7) + 0.25 * bp(rng.standard_normal(len(t)), 60, 400) * np.exp(-t * 40))


def dhol_tak(g=1.0):
    t = tv(0.18)
    n = bp(rng.standard_normal(len(t)), 600, 2600) * np.exp(-t * 38)
    return g * (0.8 * n + 0.4 * np.sin(2 * np.pi * 420 * t) * np.exp(-t * 45))


def manjira(g=1.0, d=0.6):
    t = tv(d)
    parts = [3150, 4710, 5990, 7380, 8930]
    s = sum(np.sin(2 * np.pi * p * t + rng.uniform(0, 6)) / (i + 1) for i, p in enumerate(parts))
    return g * 0.35 * s * np.exp(-t * 6) * (1 - np.exp(-t * 900))


def bell(f0, g=1.0, d=4.0):
    t = tv(d)
    ratios = [1, 2.0, 2.76, 5.4, 8.93]
    s = sum(np.sin(2 * np.pi * f0 * r * t) * np.exp(-t * (0.6 + i * 0.9)) / (i + 1) for i, r in enumerate(ratios))
    return g * 0.3 * s * (1 - np.exp(-t * 600))


def tanpura(root, seconds):
    """Sa-Pa-Sa'-Sa drone with jawari shimmer."""
    out = np.zeros(int(seconds * SR))
    pluck = 1.6
    notes = [root - 5, root, root, root - 12]        # Pa (below), Sa, Sa, low Sa
    k = 0
    t0 = 0.0
    while t0 < seconds:
        m = notes[k % 4]
        t = tv(pluck * 2.6)
        f = hz(m)
        s = np.zeros(len(t))
        for h in range(1, 14):
            shimmer = 1 + 0.5 * np.sin(2 * np.pi * (0.7 + h * 0.13) * t + h)
            s += np.sin(2 * np.pi * f * h * t) * (1 / h ** 0.9) * shimmer * np.exp(-t * (0.35 + h * 0.05))
        s *= (1 - np.exp(-t * 80)) * 0.12
        i = int(t0 * SR)
        j = min(len(out), i + len(s))
        out[i:j] += s[:j - i]
        if j - i < len(s):                     # wrap
            out[:len(s) - (j - i)] += s[j - i:]
        t0 += pluck
        k += 1
    return out


def bansuri(m, d, g=1.0):
    t = tv(d + 0.25)
    f = hz(m) * (1 + 0.006 * np.sin(2 * np.pi * 5.2 * t) * np.clip(t / 0.4, 0, 1))
    ph = 2 * np.pi * np.cumsum(f) / SR
    tone = np.sin(ph) + 0.18 * np.sin(2 * ph) + 0.06 * np.sin(3 * ph)
    breath = bp(rng.standard_normal(len(t)), 1500, 6000) * 0.05
    env = np.clip(t / 0.06, 0, 1) * np.clip((d + 0.25 - t) / 0.25, 0, 1)
    return g * 0.32 * (tone + breath) * env


def harmonium(ms, d, g=1.0):
    t = tv(d + 0.3)
    s = np.zeros(len(t))
    for m in ms:
        f = hz(m)
        for h in range(1, 9):
            s += np.sin(2 * np.pi * f * h * t * (1 + 0.0015 * (h % 2))) * (0.9 ** h) * (1.2 if h % 2 else 0.8)
    env = np.clip(t / 0.08, 0, 1) * np.clip((d + 0.3 - t) / 0.3, 0, 1)
    return g * 0.05 * s * env


def reverb(x, secs=2.2, wet=0.25):
    t = tv(secs)
    ir = rng.standard_normal(len(t)) * np.exp(-t * 3.2)
    ir[0] = 0
    ir /= np.abs(ir).sum() ** 0.5 * 20
    y = fftconvolve(x, ir)[: len(x)]
    tail = fftconvolve(x, ir)[len(x):]
    y[: len(tail)] += tail[: len(y)]          # wrap tail for a seamless loop
    return (1 - wet) * x + wet * y


SCALES = {"bhupali": [0, 2, 4, 7, 9], "durga": [0, 2, 5, 7, 9], "malkauns": [0, 3, 5, 8, 10]}


def melody(scale, root, bars, beats_per_bar, rng_):
    sc = SCALES[scale]
    pool = [root + o * 12 + s for o in (0, 1) for s in sc] + [root + 24]
    phrase = []
    idx = 4
    for _ in range(2 * beats_per_bar):
        idx = int(np.clip(idx + rng_.choice([-2, -1, -1, 0, 1, 1, 2]), 0, len(pool) - 1))
        dur = rng_.choice([1, 1, 2, 0.5, 0.5]) if beats_per_bar > 3 else rng_.choice([1, 2, 1])
        phrase.append((pool[idx], dur))
    return phrase


def make(name, bpm, scale, root, style, seconds=64, seed=1):
    r = np.random.default_rng(seed)
    T = Track(seconds)
    beat = 60 / bpm
    T.b[0] += reverb(tanpura(root - 12, seconds), 2.5, 0.35)
    T.b[1] += reverb(tanpura(root - 12, seconds), 2.5, 0.35)
    nbeats = int(seconds / beat)
    if style in ("garba", "dhol"):
        # garba 6-count (dadra feel): bass on 1 and 4, tak on 3 and 6, ghost on 5
        sub = beat / 2
        for i in range(int(seconds / sub)):
            p = i % 6
            t = i * sub
            if p in (0, 3):
                T.add(dhol_bass(0.9 if p == 0 else 0.7), t, -0.1)
            if p in (2, 5):
                T.add(dhol_tak(0.55), t, 0.15)
            if p == 4 and style == "dhol":
                T.add(dhol_tak(0.3), t, 0.2)
            if p in (0, 3):
                T.add(manjira(0.35), t + 0.01, 0.5)
            elif style == "dhol" and p in (1, 4):
                T.add(manjira(0.15, 0.25), t, 0.5)
    else:   # aarti / calm: slow manjira + bells
        for i in range(nbeats):
            if i % 2 == 0:
                T.add(manjira(0.22 if style == "aarti" else 0.1), i * beat, 0.4)
        for t in np.arange(0, seconds, 8 * beat):
            T.add(bell(hz(root + 24), 0.5 if style == "aarti" else 0.25), t, -0.4)
    # harmonium chords (Sa / Ma or Pa) every 4 beats
    for i, t in enumerate(np.arange(0, seconds, 4 * beat)):
        ch = [root, root + 7, root + 12] if i % 2 == 0 else [root + 5, root + 9 if scale != "malkauns" else root + 8, root + 12]
        T.add(harmonium(ch, 4 * beat, 0.8 if style != "calm" else 0.5), t, -0.25)
    # bansuri melody: A A B A
    ph_a = melody(scale, root + 12, 2, 4, r)
    ph_b = melody(scale, root + 12, 2, 4, r)
    t = 4 * beat
    seq = [ph_a, ph_a, ph_b, ph_a]
    k = 0
    while t < seconds - 2 * beat:
        for m, d in seq[k % 4]:
            T.add(bansuri(m, d * beat * 0.95, 0.9), t, 0.2)
            t += d * beat
        t += 2 * beat
        k += 1
    y = T.b
    y[0], y[1] = reverb(y[0], 1.6, 0.18), reverb(y[1], 1.6, 0.18)
    y /= np.max(np.abs(y)) * 1.12
    OUT.mkdir(parents=True, exist_ok=True)
    wav = OUT / f"{name}.wav"
    import wave
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((y.T * 32767).astype("<i2").tobytes())
    mp3 = OUT / f"{name}.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-af", "loudnorm=I=-18:TP=-2",
                    "-b:a", "192k", str(mp3)], check=True)
    wav.unlink()
    return mp3


TRACKS = [
    ("garba_bhupali", 118, "bhupali", 62, "garba", "garba"),
    ("dhol_durga", 128, "durga", 64, "dhol", "energetic"),
    ("aarti_bhupali", 84, "bhupali", 60, "aarti", "aarti"),
    ("shakti_malkauns", 96, "malkauns", 61, "garba", "powerful"),
    ("calm_durga", 70, "durga", 62, "calm", "calm"),
]

if __name__ == "__main__":
    rows = []
    for i, (name, bpm, scale, root, style, mood) in enumerate(TRACKS):
        make(name, bpm, scale, root, style, seed=i + 3)
        rows.append({"file": f"{name}.mp3", "title": name.replace("_", " ").title(),
                     "artist": "Meldi ane Chamunda no ghelo (own work)", "license": "own work",
                     "mood": mood})
        print("wrote", name)
    with open(OUT / "credits.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
