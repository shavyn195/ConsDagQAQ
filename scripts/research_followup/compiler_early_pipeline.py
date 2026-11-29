"""Wait for the established GPU lock, then execute fixed SFT and signal census."""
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
from common import sha


def utc():return datetime.now(timezone.utc).isoformat()


def write_state(**values):
    temp=ROOT/'pipeline_state.tmp'
    temp.write_text(json.dumps(dict(utc=utc(),pid=os.getpid(),**values),indent=2))
    temp.replace(ROOT/'pipeline_state.json')


def stage(name,command,seconds,env,fd):
    write_state(status='running',stage=name)
    with (ROOT/(name+'.log')).open('x') as log:
        result=subprocess.run(command,cwd=ROOT,env=env,pass_fds=(fd,),stdout=log,
            stderr=subprocess.STDOUT,timeout=seconds)
    assert result.returncode==0,(name,result.returncode)


def main():
    assert not (ROOT/'pipeline_state.json').exists()
    reg=json.loads((ROOT/'deployment_registration.json').read_text())
    for name,digest in reg['sha256'].items():assert sha(ROOT/name)==digest,name
    cfg=json.loads((ROOT/'configs/compiler_early_sft_20261129_v1.json').read_text())
    assert sha(ROOT/cfg['data'])==cfg['train_sha256']
    assert sha(ROOT/cfg['model']/'model.safetensors')==cfg['model_sha256']
    assert sha(ROOT/cfg['model']/'tokenizer.json')==cfg['tokenizer_sha256']
    assert sha(ROOT/'reference_panel/train.jsonl')==cfg['panel_sha256']
    write_state(status='waiting_for_gpu')
    deadline=time.monotonic()+cfg['wait_seconds_cap']
    while time.monotonic()<deadline:
        gpu=gpu_state('0');require_device(gpu)
        assert gpu['uuid']==cfg['gpu_uuid']
        if not idle(gpu):time.sleep(15);continue
        try:
            lock=GpuLock(gpu['uuid']);lock.__enter__()
        except ValueError:
            time.sleep(15);continue
        try:
            if not idle(gpu_state('0')):continue
            receipt=dict(acquired_utc=utc(),gpu=gpu,path=str(lock.path))
            (ROOT/'gpu_lock_receipt.json').write_text(json.dumps(receipt,indent=2))
            env=dict(os.environ,CONSDAG_PARITY_LOCK_HELD='1',CONSDAG_V6_LOCK_FD=str(lock.fd),
                CONSDAG_V6_GPU_UUID=gpu['uuid'],CUDA_VISIBLE_DEVICES=gpu['uuid'],
                OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
            out=ROOT/'results'
            stage('sft',[sys.executable,'-u','scripts/research_followup/compiler_early_sft.py',
                '--config','configs/compiler_early_sft_20261129_v1.json','--output','results/sft'],
                cfg['sft_seconds_cap'],env,lock.fd)
            metadata=json.loads((out/'sft/metadata.json').read_text())
            assert metadata['optimizer_steps']==128 and metadata['status']=='complete'
            # Only newly generated file hashes are substituted, before any probe output exists.
            probe=json.loads((ROOT/'configs/compiler_early_probe_template_20261129_v1.json').read_text())
            probe.update(metadata_sha256=sha(out/'sft/metadata.json'),
                adapter_model_sha256=sha(out/'sft/adapter/adapter_model.safetensors'),
                adapter_config_sha256=sha(out/'sft/adapter/adapter_config.json'))
            probe_config=out/'probe_config.json';probe_config.write_text(json.dumps(probe,indent=2))
            stage('probe',[sys.executable,'-u','scripts/research_followup/compiler_early_signal_probe.py',
                '--model',cfg['model'],'--adapter','results/sft/adapter','--metadata','results/sft/metadata.json',
                '--train-data',cfg['data'],'--panel','reference_panel/train.jsonl',
                '--runtime-lock','configs/common_runtime_20261129.json','--config',str(probe_config),
                '--output','results/probe'],cfg['probe_seconds_cap'],env,lock.fd)
            done=json.loads((out/'probe/completion.json').read_text())
            assert done['status']=='complete_replay_verified'
            for name,digest in reg['sha256'].items():assert sha(ROOT/name)==digest,name
            write_state(status='complete_replay_verified',sft_steps=128,
                suggest_full_factorial_grpo=json.loads((out/'probe/summary.json').read_text())['suggest_full_factorial_grpo'])
            return
        finally:
            lock.__exit__(None,None,None)
            p=ROOT/'gpu_lock_receipt.json'
            if p.exists():
                record=json.loads(p.read_text());record['released_utc']=utc()
                p.write_text(json.dumps(record,indent=2))
    write_state(status='expired_without_launch')


if __name__=='__main__':
    try:main()
    except BaseException as error:
        write_state(status='failed',error=repr(error));raise
