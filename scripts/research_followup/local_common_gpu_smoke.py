"""Hold the local project GPU lock for the common real-model CUDA check."""
import json
import os
from pathlib import Path
import subprocess
import sys

from compiler_reward_runner_v3 import gpu_lock

ROOT = Path(__file__).resolve().parents[2]

if __name__ == '__main__':
    cfg = json.loads((ROOT/'configs/compiler_reward_separation_20261129_v3.json').read_text())
    env = dict(os.environ, CONSDAG_PARITY_LOCK_HELD='1')
    output = ROOT/'outputs/environment_alignment_20261129_v1/parity_local_real_cuda_v1.json'
    assert not output.exists(), 'Preserve existing CUDA evidence'
    with gpu_lock(cfg):
        subprocess.run([
            sys.executable, str(ROOT/'scripts/research_followup/common_gpu_model_smoke.py'),
            '--model', str(ROOT/cfg['model']), '--adapter', str(ROOT/cfg['adapter']),
            '--row', str(ROOT/'outputs/environment_alignment_20261129_v1/same_row.json'),
            '--runtime-lock', str(ROOT/'configs/common_runtime_20261129.json'),
            '--output', str(output),
        ], cwd=ROOT, env=env, check=True)
