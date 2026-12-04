"""Acquire the shared GPU lock and run the bounded credit experiment."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.root/'src'))
    from run_v6_relay import GpuLock, gpu_state, idle, require_device
    cfg = json.loads(args.config.read_text())
    args.out.mkdir(parents=True, exist_ok=True)
    state_path = args.out/'waiter_state.json'
    if state_path.exists():
        raise ValueError('Prior waiter is preserved; use a fresh run directory')

    def state(status, **extra):
        record = dict(status=status, pid=os.getpid(),
                      utc=datetime.now(timezone.utc).isoformat(), **extra)
        temp = state_path.with_suffix('.tmp')
        temp.write_text(json.dumps(record, indent=2))
        temp.replace(state_path)
        print(json.dumps(record), flush=True)

    state('waiting_for_gpu')
    deadline = time.monotonic()+cfg['wait_seconds_cap']
    while time.monotonic() < deadline:
        dependency = Path(cfg['calibration_reference'])
        if (dependency/'failure.json').exists():
            state('dependency_failed'); return
        if not (dependency/'completion.json').exists():
            time.sleep(20); continue
        done = json.loads((dependency/'completion.json').read_text())
        if done.get('status') != 'complete':
            state('dependency_incomplete'); return
        gpu = gpu_state('0')
        require_device(gpu)
        if idle(gpu):
            try:
                lock = GpuLock(gpu['uuid'])
                lock.__enter__()
            except ValueError:
                time.sleep(20)
                continue
            try:
                if not idle(gpu_state('0')):
                    time.sleep(20)
                    continue
                command = [sys.executable,
                    str(Path(__file__).with_name('contribution1_deterministic_cross.py')),
                    '--root', str(args.root), '--out', str(args.out), '--config', str(args.config)]
                pythonpath = os.pathsep.join((str(args.root/'src'),
                                              '/root/ConsDagSubmissionReview/src'))
                if os.environ.get('PYTHONPATH'):
                    pythonpath += os.pathsep + os.environ['PYTHONPATH']
                env = {**os.environ, 'CUDA_VISIBLE_DEVICES': '0', 'OMP_NUM_THREADS': '1',
                       'PYTHONPATH': pythonpath,
                       'CONSDAG_V6_LOCK_FD': str(lock.fd), 'CONSDAG_V6_GPU_UUID': gpu['uuid']}
                child = subprocess.Popen(command, env=env, pass_fds=(lock.fd,), start_new_session=True)
                state('running', child_pid=child.pid,
                      active_seconds_cap=cfg['active_seconds_cap'])
                try:
                    code = child.wait(timeout=cfg['active_seconds_cap'])
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGTERM)
                    try:
                        child.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                    state('incomplete', reason='active_budget_exhausted')
                    return
                done = json.loads((args.out/'completion.json').read_text()) \
                    if (args.out/'completion.json').exists() else {}
                state('complete' if code == 0 and done.get('status') == 'complete' else 'incomplete',
                      exit_code=code, completion=done)
                return
            finally:
                lock.__exit__(None, None, None)
        time.sleep(20)
    state('expired_without_launch')


if __name__ == '__main__':
    main()
