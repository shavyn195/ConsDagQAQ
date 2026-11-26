"""Run the wording diagnostic after complete main controls and the memory/RL queue."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from common import sha


def active_processes(root, names, proc_root=Path('/proc')):
    active = []
    for process in proc_root.iterdir():
        if not process.name.isdigit(): continue
        try:
            text = (process / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
            if str(root) in text and any(name in text for name in names): active.append(int(process.name))
        except (FileNotFoundError, PermissionError, ProcessLookupError): pass
    return active


def dependency_state(fair, predecessor, proc_root=Path('/proc')):
    main_active = active_processes(fair.parent, ('contribution1_fair_controls.py',), proc_root)
    if main_active: return dict(ready=False, reason='main_controls_running', pids=main_active)
    if not (fair.parent / 'launch.json').exists(): return dict(ready=False, reason='main_not_launched')
    if not (fair / 'completion.json').exists(): return dict(ready=False, fatal=True, reason='main_terminated_incomplete')
    done = json.loads((fair / 'completion.json').read_text())
    assert done['status'] == 'complete'
    assert done['results_sha256'] == sha(fair / 'results.json') and done['calls_sha256'] == sha(fair / 'calls.jsonl')
    if not (predecessor / 'launch.json').exists(): return dict(ready=False, reason='memory_rl_not_launched')
    prior_active = active_processes(predecessor, ('contribution2_wait.py', 'contribution2_memory_grpo.py'), proc_root)
    if prior_active: return dict(ready=False, reason='memory_rl_processes_running', pids=prior_active)
    state_file = predecessor / 'results/waiter_state.json'
    state = json.loads(state_file.read_text()) if state_file.exists() else None
    return dict(ready=True, reason='main_complete_and_memory_rl_processes_terminated', predecessor_state=state)


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--config', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    sys.path.insert(0, str(a.root / 'src'))
    from run_v6_relay import GpuLock, gpu_state, idle, require_device
    cfg = json.loads(a.config.read_text())
    a.out.mkdir(parents=True, exist_ok=True)
    state_file = a.out / 'waiter_state.json'
    assert not state_file.exists(), 'Preserve prior waiter'
    def state(status, **extra):
        record = dict(status=status, pid=os.getpid(), utc=datetime.now(timezone.utc).isoformat(), **extra)
        temp = state_file.with_suffix('.tmp'); temp.write_text(json.dumps(record, indent=2)); temp.replace(state_file)
        print(json.dumps(record), flush=True)
    state('waiting_for_main_and_memory_rl')
    try:
        deadline = time.monotonic() + cfg['wait_seconds_cap']
        while time.monotonic() < deadline:
            prior = dependency_state(Path(cfg['fair']), Path(cfg['predecessor']))
            if prior.get('fatal'):
                state('dependency_failed', detail=prior); return
            if prior['ready']:
                gpu = gpu_state('0'); require_device(gpu)
                if idle(gpu):
                    try: lock = GpuLock(gpu['uuid']); lock.__enter__()
                    except ValueError:
                        time.sleep(30); continue
                    try:
                        if not idle(gpu_state('0')) or not dependency_state(Path(cfg['fair']), Path(cfg['predecessor']))['ready']: continue
                        command = [sys.executable, str(Path(__file__).with_name(cfg['worker'])),
                                   '--root', str(a.root), '--out', str(a.out), '--config', str(a.config)]
                        env = {**os.environ, 'CUDA_VISIBLE_DEVICES': '0', 'OMP_NUM_THREADS': '1',
                               'CONSDAG_V6_LOCK_FD': str(lock.fd), 'CONSDAG_V6_GPU_UUID': gpu['uuid']}
                        child = subprocess.Popen(command, env=env, pass_fds=(lock.fd,), start_new_session=True)
                        state('running', child_pid=child.pid, dependency=prior)
                        try: code = child.wait(timeout=cfg['active_seconds_cap'] + 150)
                        except subprocess.TimeoutExpired:
                            os.killpg(child.pid, signal.SIGTERM)
                            try: child.wait(timeout=15)
                            except subprocess.TimeoutExpired: os.killpg(child.pid, signal.SIGKILL); child.wait()
                            state('incomplete', reason='active_budget_exhausted'); return
                        done = json.loads((a.out / 'completion.json').read_text()) if (a.out / 'completion.json').exists() else {}
                        state('complete' if code == 0 and done.get('status') == 'complete' else 'incomplete', exit_code=code)
                        return
                    finally: lock.__exit__(None, None, None)
            time.sleep(30)
        state('expired_without_launch')
    except Exception as exc:
        state('failed', reason=f'{type(exc).__name__}: {exc}'); raise


if __name__ == '__main__': main()
