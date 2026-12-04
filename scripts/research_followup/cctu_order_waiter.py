"""Bounded execution on the existing physical-GPU lock."""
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

root=Path(__file__).resolve().parents[2]
state_path=root/'state.json'
def state(status, **extra):
    value=dict(status=status,utc=datetime.now(timezone.utc).isoformat(),pid=os.getpid(),**extra)
    temp=state_path.with_suffix('.tmp');temp.write_text(json.dumps(value,indent=2));temp.replace(state_path)
    print(json.dumps(value),flush=True)

if __name__=='__main__':
    assert not state_path.exists(), 'Preserve existing waiter'
    state('waiting_for_gpu')
    deadline=time.monotonic()+600
    try:
        while time.monotonic()<deadline:
            gpu=gpu_state('0');require_device(gpu)
            if not idle(gpu):time.sleep(20);continue
            try:
                lock=GpuLock(gpu['uuid']);lock.__enter__()
            except ValueError:time.sleep(20);continue
            try:
                if not idle(gpu_state('0')):continue
                env={**os.environ,'CUDA_VISIBLE_DEVICES':'0','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1',
                     'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1',
                     'CONSDAG_V6_LOCK_FD':str(lock.fd),'CONSDAG_V6_GPU_UUID':gpu['uuid']}
                entry='cctu_coverage_diagnostic.py' if '--coverage' in sys.argv else 'cctu_order_probe.py'
                args=[sys.executable,str(Path(__file__).with_name(entry)),'run',
                      '--panel',str(root/'panel'),'--out',str(root/'results')]
                if '--evidence' in sys.argv:args.append('--evidence')
                if '--paired' in sys.argv:args.append('--paired')
                child=subprocess.Popen(args,env=env,pass_fds=(lock.fd,),start_new_session=True)
                state('running',child_pid=child.pid,gpu_uuid=gpu['uuid'],active_seconds_cap=1800)
                try:code=child.wait(timeout=1800)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid,signal.SIGTERM)
                    try:child.wait(timeout=15)
                    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
                    state('incomplete',reason='active_time_cap');break
                done=root/'results/completion.json'
                state('complete' if code==0 and done.exists() else 'failed',exit_code=code)
                break
            finally:lock.__exit__(None,None,None)
        else:state('expired_without_launch')
    except Exception as exc:
        state('failed',error=type(exc).__name__,message=str(exc));raise
