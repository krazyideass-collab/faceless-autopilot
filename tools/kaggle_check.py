"""Quick test: can our Kaggle account run a free-GPU notebook yet?"""
import logging, os, sys
from pathlib import Path
sys.path.insert(0, os.getcwd())
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
from autopilot import kaggle_gpu
code = "import torch, subprocess\nprint('GPU:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')\nprint(subprocess.run(['nvidia-smi','-L'],capture_output=True,text=True).stdout)\nopen('/kaggle/working/ok.txt','w').write('ok')\n"
try:
    files = kaggle_gpu.run_gpu_script(code, "iron-agora-gpu-check", Path("output"), timeout_min=100)
    print("KAGGLECHECK OK", [f.name for f in files])
except BaseException as e:  # noqa: BLE001
    print("KAGGLECHECK FAILED", e)
