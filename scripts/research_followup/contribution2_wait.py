"""Queue behind contribution 1, preserving failed/partial artifacts and GPU ownership."""
import argparse
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from common import sha


def predecessor_state(path):
    """A marker alone is insufficient while its process still owns the GPU."""
    launch=path/'launch.json'
    if not launch.exists():return dict(ready=False,reason='predecessor_not_launched')
    active=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        try:
            cmd=(proc/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
            if str(path) in cmd and 'contribution1_fair_controls.py' in cmd:
                active.append(int(proc.name))
        except (FileNotFoundError,PermissionError,ProcessLookupError):pass
    if active:return dict(ready=False,reason='predecessor_running',pids=active)
    for label in ('completion','failure'):
        marker=path/'results'/f'{label}.json'
        if marker.exists():
            record=json.loads(marker.read_text())
            if label=='completion':assert record['results_sha256']==sha(path/'results/results.json')
            return dict(ready=True,reason='predecessor_'+label,record=record)
    # timeout can terminate the predecessor before its failure handler writes.
    # The retained launch record and absence of its process establish termination.
    return dict(ready=True,reason='predecessor_terminated_without_marker',launch=json.loads(launch.read_text()))


def main():
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True)
    p.add_argument('--out',type=Path,required=True);p.add_argument('--config',type=Path,required=True);a=p.parse_args()
    sys.path.insert(0,str(a.root/'src'))
    from run_v6_relay import GpuLock,gpu_state,idle,require_device
    cfg=json.loads(a.config.read_text());a.out.mkdir(parents=True,exist_ok=True)
    path=a.out/'waiter_state.json'
    if path.exists():raise ValueError('Prior waiter preserved; use a fresh run directory')
    def state(status,**extra):
        record=dict(status=status,pid=os.getpid(),utc=datetime.now(timezone.utc).isoformat(),**extra)
        temp=path.with_suffix('.tmp');temp.write_text(json.dumps(record,indent=2));temp.replace(path)
        print(json.dumps(record),flush=True)
    state('waiting_for_contribution1')
    try:
        deadline=time.monotonic()+cfg['wait_seconds_cap']
        while time.monotonic()<deadline:
            prior=predecessor_state(Path(cfg['predecessor']))
            if prior['ready']:
                gpu=gpu_state('0');require_device(gpu)
                if idle(gpu):
                    try:lock=GpuLock(gpu['uuid']);lock.__enter__()
                    except ValueError:
                        time.sleep(30);continue
                    try:
                        if not idle(gpu_state('0')) or not predecessor_state(Path(cfg['predecessor']))['ready']:continue
                        command=[sys.executable,str(Path(__file__).with_name(cfg['worker'])),'--root',str(a.root),'--out',str(a.out),'--config',str(a.config)]
                        env={**os.environ,'CUDA_VISIBLE_DEVICES':'0','OMP_NUM_THREADS':'1','CONSDAG_V6_LOCK_FD':str(lock.fd),'CONSDAG_V6_GPU_UUID':gpu['uuid']}
                        child=subprocess.Popen(command,env=env,pass_fds=(lock.fd,),start_new_session=True)
                        state('running',child_pid=child.pid,predecessor=prior,active_seconds_cap=cfg['active_seconds_cap'])
                        try:code=child.wait(timeout=cfg['active_seconds_cap'])
                        except subprocess.TimeoutExpired:
                            os.killpg(child.pid,signal.SIGTERM)
                            try:child.wait(timeout=15)
                            except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
                            state('incomplete',reason='active_budget_exhausted');return
                        done=json.loads((a.out/'completion.json').read_text()) if (a.out/'completion.json').exists() else {}
                        state('complete' if code==0 and done.get('status')=='complete' else 'incomplete',exit_code=code,completion=done)
                        return
                    finally:lock.__exit__(None,None,None)
            time.sleep(30)
        state('expired_without_launch')
    except Exception as exc:
        state('failed',reason=f'{type(exc).__name__}: {exc}');raise


if __name__=='__main__':main()
