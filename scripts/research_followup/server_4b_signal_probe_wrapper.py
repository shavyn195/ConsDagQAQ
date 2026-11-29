"""Run the registered training-only signal probe under the existing GPU lock."""
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from run_v6_relay import GpuLock,gpu_state,idle,require_device


def utc():return datetime.now(timezone.utc).isoformat()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


if __name__=='__main__':
    registration=json.loads((ROOT/'registration.json').read_text())
    for name,digest in registration['sha256'].items():assert sha(ROOT/name)==digest,name
    cfg_path=ROOT/'configs/compiler_4b_signal_probe_20261129_v1.json'
    cfg=json.loads(cfg_path.read_text())
    record=dict(started_utc=utc(),pid=os.getpid(),status='checking',source_sha256=registration['sha256'])
    try:
        gpu=gpu_state('0');require_device(gpu);assert idle(gpu),gpu
        assert gpu['uuid']=='GPU-9dde696c-de61-b1f2-eaf9-63b669eba739'
        record['before_gpu']=gpu
        with GpuLock(gpu['uuid']) as lock:
            assert idle(gpu_state('0'))
            record.update(lock_path=str(lock.path),lock_acquired_utc=utc(),status='running')
            (ROOT/'lock_record.json').write_text(json.dumps(record,indent=2))
            env=dict(os.environ,CONSDAG_PARITY_LOCK_HELD='1',CONSDAG_V6_LOCK_FD=str(lock.fd),
                CONSDAG_V6_GPU_UUID=gpu['uuid'],CUDA_VISIBLE_DEVICES=gpu['uuid'],OMP_NUM_THREADS='1',MKL_NUM_THREADS='1')
            args=[sys.executable,str(ROOT/'scripts/research_followup/compiler_signal_probe.py'),
                '--model','/root/ConsDagV6Frozen/models/Qwen3-4B',
                '--adapter','/root/ConsDagV6Frozen/outputs/e1/Qwen3-4B-v5-seed42/adapter',
                '--metadata','/root/ConsDagV6Frozen/outputs/e1/Qwen3-4B-v5-seed42/metrics.json',
                '--train-data','/root/ConsDagV5/data/processed_v5/train.jsonl',
                '--panel',str(ROOT/'panel/train.jsonl'),
                '--runtime-lock',str(ROOT/'configs/common_runtime_20261129.json'),
                '--config',str(cfg_path),'--output',str(ROOT/'results')]
            record['command']=args
            (ROOT/'lock_record.json').write_text(json.dumps(record,indent=2))
            with (ROOT/'run.log').open('x') as log:
                child=subprocess.run(args,env=env,stdout=log,stderr=subprocess.STDOUT,
                    pass_fds=(lock.fd,),timeout=cfg['active_seconds_cap'])
            record.update(returncode=child.returncode,child_completed_utc=utc())
        record['lock_released_utc']=utc()
        with GpuLock(gpu['uuid']):record['release_reacquire_passed']=True
        record['after_gpu']=gpu_state('0')
        record['status']='PASS' if child.returncode==0 else 'FAIL'
        assert child.returncode==0,(ROOT/'run.log').read_text()[-3000:]
    except Exception as e:
        record.update(status='FAIL',error=repr(e));raise
    finally:
        record['finished_utc']=utc()
        (ROOT/'lock_record.json').write_text(json.dumps(record,indent=2))
        print(json.dumps({k:v for k,v in record.items() if k!='source_sha256'}),flush=True)
