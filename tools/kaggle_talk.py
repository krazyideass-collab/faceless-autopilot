# Runs on a free Kaggle GPU (T4). Makes talking close-ups, one per item, in one session:
#   1) a realistic face from SDXL-Turbo (open-source)
#   2) head, eye and lip movement matched to our voiceover with SadTalker (open-source)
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

# 2) SadTalker (installed once)
sh("git clone -q --depth 1 https://github.com/OpenTalker/SadTalker /tmp/st")
# Kaggle moved to Python 3.13: basicsr must build against the installed torch (no build isolation),
# and numpy<2 has no wheel there, so SadTalker's old numpy aliases are patched instead.
sh("pip install -q face_alignment==1.3.5 imageio-ffmpeg yacs kornia safetensors pydub resampy av lmdb tb-nightly addict future scikit-image yapf")
sh("pip install -q --no-build-isolation basicsr")
sh("pip install -q --no-build-isolation --no-deps facexlib gfpgan filterpy")
for f in glob.glob("/tmp/st/src/**/*.py", recursive=True):
    s = open(f).read()
    t = (s.replace("np.float)", "float)").replace("np.float,", "float,").replace("np.float ", "float ")
          .replace("np.int)", "int)").replace("np.int,", "int,").replace("np.bool)", "bool)"))
    if t != s:
        open(f, "w").write(t)
# newer torchvision dropped functional_tensor; basicsr still imports it
for f in glob.glob(sys.prefix + "/lib/python3*/site-packages/basicsr/data/degradations.py") + \
         glob.glob("/usr/local/lib/python3*/*-packages/basicsr/data/degradations.py"):
    s = open(f).read().replace("torchvision.transforms.functional_tensor", "torchvision.transforms.functional")
    open(f, "w").write(s)
sh("cd /tmp/st && bash scripts/download_models.sh")
for it in ITEMS:
    n = it["name"]
    sh(f"cd /tmp/st && python inference.py --driven_audio {W}/in/{n}.wav --source_image {W}/face_{n}.png "
       f"--result_dir {W}/res_{n} --still --preprocess full --enhancer gfpgan --size 512")
    out = sorted(glob.glob(f"{W}/res_{n}/**/*.mp4", recursive=True))
    shutil.copy(out[-1], f"{W}/talk_{n}.mp4")
    shutil.rmtree(f"{W}/res_{n}", ignore_errors=True)
    print(f"DONE talk_{n}.mp4", flush=True)
shutil.rmtree(f"{W}/in", ignore_errors=True)
