"""Run the registered local experiment, then replay completed outputs."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'outputs/compiler_reward_separation_20261129_v3'


def write_state(**values):
    (OUT/'job_state.json').write_text(json.dumps(
        dict(utc=datetime.now(timezone.utc).isoformat(), pid=os.getpid(), **values),
        indent=2), encoding='utf8')


if __name__ == '__main__':
    assert not (OUT/'job_state.json').exists(), 'Do not restart or overwrite a registered job'
    assert json.loads((OUT/'panel_identity_receipt.json').read_text())['status'] == 'PASS'
    assert json.loads((OUT/'smoke.json').read_text())['status'] == 'PASS'
    assert json.loads((ROOT/'outputs/environment_alignment_20261129_v1/parity_local_real_cuda_v1.json').read_text())['status'] == 'PASS'
    registration_sha = hashlib.sha256((OUT/'registration.json').read_bytes()).hexdigest()
    write_state(status='training', registration_sha256=registration_sha)
    result = subprocess.run([sys.executable, '-u', '-X', 'utf8',
        'scripts/research_followup/compiler_reward_runner_v3.py', 'run'], cwd=ROOT)
    write_state(status='auditing' if result.returncode == 0 else 'failed',
                train_exit_code=result.returncode, registration_sha256=registration_sha)
    if result.returncode:
        sys.exit(result.returncode)
    result = subprocess.run([sys.executable, '-u', '-X', 'utf8',
        'scripts/research_followup/audit_compiler_reward_v3.py'], cwd=ROOT)
    write_state(status='complete_replay_verified' if result.returncode == 0 else 'audit_failed',
                train_exit_code=0, audit_exit_code=result.returncode,
                registration_sha256=registration_sha)
    sys.exit(result.returncode)
