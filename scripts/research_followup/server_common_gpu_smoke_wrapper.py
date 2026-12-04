"""Bounded, locked real-model check; run in an isolated server audit directory."""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from run_v6_relay import GpuLock,gpu_state,idle,require_device


def utc():return datetime.now(timezone.utc).isoformat()


if __name__=='__main__':
    out=ROOT/'results';out.mkdir(exist_ok=False)
    record=dict(started_utc=utc(),pid=os.getpid(),status='checking')
    try:
        gpu=gpu_state('0');require_device(gpu);assert idle(gpu),gpu
        assert gpu['uuid']=='GPU-9dde696c-de61-b1f2-eaf9-63b669eba739'
        record['before_gpu']=gpu
        with GpuLock(gpu['uuid']) as lock:
            assert idle(gpu_state('0'))
            record.update(lock_path=str(lock.path),lock_acquired_utc=utc(),status='running')
            (out/'lock_record.json').write_text(json.dumps(record,indent=2))
            env=dict(os.environ,CONSDAG_PARITY_LOCK_HELD='1',CONSDAG_V6_LOCK_FD=str(lock.fd),
                CONSDAG_V6_GPU_UUID=gpu['uuid'],CUDA_VISIBLE_DEVICES=gpu['uuid'],OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
            args=[sys.executable,str(Path(__file__).with_name('common_gpu_model_smoke.py')),
                '--model','/root/ConsDagV6Frozen/models/Qwen3-0.6B',
                '--adapter','/root/ConsDagV6Frozen/outputs/e1/Qwen3-0.6B-v5-seed42/adapter',
                '--row',str(ROOT/'same_row.json'),'--runtime-lock',str(ROOT/'configs/common_runtime_20261129.json'),
                '--output',str(out/'cuda_smoke_server.json')]
            with (out/'run.log').open('x') as log:
                child=subprocess.run(args,env=env,stdout=log,stderr=subprocess.STDOUT,pass_fds=(lock.fd,),timeout=300)
            record.update(returncode=child.returncode,child_completed_utc=utc())
        record['lock_released_utc']=utc()
        # Acquiring and closing a fresh FD proves the lock no longer belongs to the child.
        with GpuLock(gpu['uuid']):record['release_reacquire_passed']=True
        record['after_gpu']=gpu_state('0')
        record['status']='PASS' if child.returncode==0 else 'FAIL'
        assert child.returncode==0,(out/'run.log').read_text()[-3000:]
        assert json.loads((out/'cuda_smoke_server.json').read_text())['status']=='PASS'
    except Exception as e:
        record.update(status='FAIL',error=repr(e));raise
    finally:
        record['finished_utc']=utc()
        (out/'lock_record.json').write_text(json.dumps(record,indent=2))
        print(json.dumps(record),flush=True)
