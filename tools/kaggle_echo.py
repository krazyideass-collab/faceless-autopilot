# Runs on a free Kaggle GPU (T4). Makes talking close-ups, one per item, in one session:
#   1) a realistic face from SDXL-Turbo (open-source)
#   2) natural head, eye, expression and lip movement from the voice with EchoMimic (open-source,
#      accelerated version), in its own Python 3.10 env because Kaggle runs Python 3.13
# Output: /kaggle/working/talk_<name>.mp4 and face_<name>.png for every item (+ log)
import base64, json, os, subprocess, sys, shutil, glob
W = "/kaggle/working"
ITEMS = json.loads(base64.b64decode("__ITEMS_B64__").decode())   # [{name, audio_b64, prompt, seed}]

def sh(cmd):
    print("+", cmd, flush=True)
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    print(r.stdout[-3000:], r.stderr[-3000:], flush=True)
    if r.returncode:
        raise SystemExit(f"failed: {cmd}")

os.makedirs(f"{W}/in", exist_ok=True)
for it in ITEMS:
    open(f"{W}/in/{it['name']}.wav", "wb").write(base64.b64decode(it["audio_b64"]))

# 1) faces
import torch
from diffusers import AutoPipelineForText2Image
pipe = AutoPipelineForText2Image.from_pretrained("stabilityai/sdxl-turbo", torch_dtype=torch.float16, variant="fp16").to("cuda")
for it in ITEMS:
    img = pipe(prompt=it["prompt"], num_inference_steps=4, guidance_scale=0.0, width=768, height=768,
               generator=torch.Generator("cuda").manual_seed(int(it.get("seed", 7)))).images[0]
    img.save(f"{W}/face_{it['name']}.png")
del pipe; torch.cuda.empty_cache()

# 2) EchoMimic in a Python 3.10 env (its pinned torch 2.2 has no Python 3.13 wheels)
sh("pip install -q uv")
sh("git clone -q --depth 1 https://github.com/antgroup/echomimic /tmp/em")
sh("uv venv -q -p 3.10 /tmp/ev")
PIP = "uv pip install -q -p /tmp/ev/bin/python"
sh(f"{PIP} torch==2.2.2 torchvision==0.17.2 torchaudio==2.2.2 --index-url https://download.pytorch.org/whl/cu121")
sh(f"{PIP} numpy==1.26.4 diffusers==0.24.0 transformers==4.38.2 huggingface_hub==0.25.2 accelerate==0.27.2 "
   "mediapipe==0.10.14 torchmetrics torchtyping tqdm ffmpeg-python==0.2.0 moviepy==1.0.3 einops==0.4.1 "
   "omegaconf==2.3.0 opencv-python-headless==4.9.0.80 av==11.0.0 imageio-ffmpeg requests pillow")
sh(f"{PIP} --no-deps facenet_pytorch==2.5.0")
sh("/tmp/ev/bin/python -c \"from huggingface_hub import snapshot_download as s; s('BadToBest/EchoMimic', "
   "local_dir='/tmp/em/pretrained_weights', ignore_patterns=['*pose*','denoising_unet.pth','motion_module.pth','*.md','assets/*'])\"")
cases = "\n".join(f'  "{W}/face_{it["name"]}.png":\n    - "{W}/in/{it["name"]}.wav"' for it in ITEMS)
cfg = open("/tmp/em/configs/prompts/animation_acc.yaml").read()
cfg = cfg[:cfg.index("test_cases:")] + "test_cases:\n" + cases + "\n"
open("/tmp/em/run.yaml", "w").write(cfg)
ff = shutil.which("ffmpeg")
env = f"FFMPEG_PATH={os.path.dirname(ff)} " if ff else ""
sh(f"cd /tmp/em && {env}/tmp/ev/bin/python -u infer_audio2vid_acc.py --config ./run.yaml -W 512 -H 512 --seed 420")
for it in ITEMS:
    n = it["name"]
    outs = [p for p in glob.glob(f"/tmp/em/output/**/face_{n}_{n}_*.mp4", recursive=True) if "withaudio" not in p]
    shutil.copy(sorted(outs)[-1], f"{W}/talk_{n}.mp4")
    print(f"DONE talk_{n}.mp4", flush=True)
shutil.rmtree(f"{W}/in", ignore_errors=True)
