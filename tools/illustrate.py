"""Free illustrated keyframes for story videos (no paid tools).

Tries, in order:
  1. Gemini's image model on our free key (if the free tier allows it)
  2. SD-Turbo (open-source Stable Diffusion, runs on the CPU of a free GitHub machine)
Usage: python tools/illustrate.py out_dir "prompt 1" "prompt 2" ...
"""
from __future__ import annotations

import base64
import os
import sys
import time
from pathlib import Path

import requests

STYLE = ("2D illustrated digital painting, cinematic Indian horror animation still, detailed shading, "
         "dramatic lighting, deep blue night tones with warm amber highlights, clean line work, 16:9, "
         "no text, no watermark")


def gemini_image(prompt: str, out: Path) -> bool:
    for key in (os.environ.get("GEMINI_API_KEY"), os.environ.get("GEMINI_API_KEY_2")):
        if not key:
            continue
        for model in ("gemini-2.5-flash-image", "gemini-2.0-flash-preview-image-generation"):
            r = requests.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                              params={"key": key}, timeout=180, json={
                                  "contents": [{"parts": [{"text": f"{prompt}. {STYLE}"}]}],
                                  "generationConfig": {"responseModalities": ["IMAGE", "TEXT"]}})
            if r.status_code >= 400:
                print(f"gemini {model}: HTTP {r.status_code} {r.text[:160]}")
                continue
            for p in (r.json().get("candidates") or [{}])[0].get("content", {}).get("parts", []):
                if "inlineData" in p:
                    out.write_bytes(base64.b64decode(p["inlineData"]["data"]))
                    print(f"gemini {model}: ok")
                    return True
    return False


_PIPE = None


def sd_turbo(prompt: str, out: Path, seed: int) -> bool:
    global _PIPE
    try:
        import torch
        from diffusers import AutoPipelineForText2Image
        if _PIPE is None:
            t = time.time()
            _PIPE = AutoPipelineForText2Image.from_pretrained("stabilityai/sd-turbo", torch_dtype=torch.float32)
            _PIPE.set_progress_bar_config(disable=True)
            print(f"sd-turbo loaded in {time.time() - t:.0f}s")
        t = time.time()
        g = torch.Generator().manual_seed(seed)
        img = _PIPE(prompt=f"{prompt}, {STYLE}", num_inference_steps=2, guidance_scale=0.0,
                    width=768, height=432, generator=g).images[0]
        img = img.resize((1920, 1080))
        img.save(out)
        print(f"sd-turbo image in {time.time() - t:.0f}s")
        return True
    except Exception as e:  # noqa: BLE001
        print("sd-turbo failed:", e)
        return False


def main() -> None:
    out_dir = Path(sys.argv[1]); out_dir.mkdir(parents=True, exist_ok=True)
    engine = os.environ.get("ILLUSTRATE_ENGINE", "auto")
    for i, prompt in enumerate(sys.argv[2:]):
        out = out_dir / f"key_{i:02d}.png"
        ok = engine in ("auto", "gemini") and gemini_image(prompt, out)
        if not ok and engine in ("auto", "sd"):
            ok = sd_turbo(prompt, out, seed=1234 + i)
        print(f"{out.name}: {'ok' if ok else 'FAILED'}")


if __name__ == "__main__":
    main()
