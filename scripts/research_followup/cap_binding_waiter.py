"""Existing physical-GPU lock; bounded one-shot run, preserve all failures."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, '/root/ConsDagV6Frozen/src')
from run_v6_relay import GpuLock, gpu_state, idle, require_device

root = Path(__file__).resolve().parents[2]
cfg = json.loads((root / 'config.json').read_text())


def state(status, **extra):
    obj = dict(status=status, utc=datetime.now(timezone.utc).isoformat(), pid=os.getpid(), **extra)
    temp = root / 'state.tmp'
    temp.write_text(json.dumps(obj, indent=2))
    temp.replace(root / 'state.json')
    print(json.dumps(obj), flush=True)


if __name__ == '__main__':
    assert not (root / 'state.json').exists()
    state('waiting_for_gpu')
    deadline = time.monotonic() + 600
    try:
        while time.monotonic() < deadline:
            gpu = gpu_state('0')
            require_device(gpu)
            assert gpu['uuid'] == cfg['gpu_uuid']
            if not idle(gpu):
                time.sleep(20)
                continue
            try:
                lock = GpuLock(gpu['uuid'])
                lock.__enter__()
            except ValueError:
                time.sleep(20)
                continue
            try:
                if not idle(gpu_state('0')):
                    continue
                env = {**os.environ, 'CUDA_VISIBLE_DEVICES': '0', 'OMP_NUM_THREADS': '1', 'MKL_NUM_THREADS': '1',
                    'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
                    'CONSDAG_V6_LOCK_FD': str(lock.fd), 'CONSDAG_V6_GPU_UUID': gpu['uuid']}
                args = [sys.executable, str(Path(__file__).with_name('cap_binding_runner.py')), '--root', str(root)]
                child = subprocess.Popen(args, env=env, pass_fds=(lock.fd,), start_new_session=True)
                state('running', child_pid=child.pid, gpu_uuid=gpu['uuid'], active_seconds_cap=cfg['active_seconds_cap'])
                try:
                    code = child.wait(timeout=cfg['active_seconds_cap'])
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                    state('incomplete', reason='active_time_cap')
                    break
                state('complete' if code == 0 and (root / 'results/completion.json').exists() else 'failed', exit_code=code)
                break
            finally:
                lock.__exit__(None, None, None)
        else:
            state('expired_without_launch')
    except Exception as exc:
        state('failed', error=type(exc).__name__, message=str(exc))
        raise
