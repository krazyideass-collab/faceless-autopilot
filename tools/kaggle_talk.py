# Runs on a free Kaggle GPU (T4). Makes one talking close-up:
#   1) a realistic face from SDXL-Turbo (open-source)
#   2) head, eye and lip movement matched to our voiceover with SadTalker (open-source)
# Output: /kaggle/working/talk.mp4  (+ face.png, log)
import base64, os, subprocess, sys, shutil, glob
W = "/kaggle/working"
AUDIO_B64 = "__AUDIO_B64__"
FACE_PROMPT = "__FACE_PROMPT__"

def sh(cmd):
    print("+", cmd, flush=True)
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    print(r.stdout[-3000:], r.stderr[-3000:], flush=True)
    if r.returncode:
        raise SystemExit(f"failed: {cmd}")

os.makedirs(f"{W}/in", exist_ok=True)
open(f"{W}/in/line.wav", "wb").write(base64.b64decode(AUDIO_B64))

# 1) face
import torch
from diffusers import AutoPipelineForText2Image
pipe = AutoPipelineForText2Image.from_pretrained("stabilityai/sdxl-turbo", torch_dtype=torch.float16, variant="fp16").to("cuda")
img = pipe(prompt=FACE_PROMPT, num_inference_steps=4, guidance_scale=0.0, width=768, height=768,
           generator=torch.Generator("cuda").manual_seed(7)).images[0]
img.save(f"{W}/face.png")
del pipe; torch.cuda.empty_cache()

# 2) SadTalker
sh("git clone -q --depth 1 https://github.com/OpenTalker/SadTalker /tmp/st")
sh("pip install -q face_alignment==1.3.5 imageio-ffmpeg yacs kornia gfpgan basicsr facexlib safetensors pydub resampy av 'numpy<2'")
# newer torchvision dropped functional_tensor; basicsr still imports it
for f in glob.glob(sys.prefix + "/lib/python3*/site-packages/basicsr/data/degradations.py") + \
         glob.glob("/usr/local/lib/python3*/*-packages/basicsr/data/degradations.py"):
    s = open(f).read().replace("torchvision.transforms.functional_tensor", "torchvision.transforms.functional")
    open(f, "w").write(s)
sh("cd /tmp/st && bash scripts/download_models.sh")
sh(f"cd /tmp/st && python inference.py --driven_audio {W}/in/line.wav --source_image {W}/face.png "
   f"--result_dir {W}/res --still --preprocess full --enhancer gfpgan --size 512")
out = sorted(glob.glob(f"{W}/res/**/*.mp4", recursive=True))
shutil.copy(out[-1], f"{W}/talk.mp4")
shutil.rmtree(f"{W}/res", ignore_errors=True)
print("DONE talk.mp4", flush=True)
