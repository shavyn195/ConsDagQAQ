"""Deploy a sealed fixed-step SFT/probe pipeline and observe its queue state."""
from datetime import datetime,timezone
import json
from pathlib import Path
import zipfile
from common import sha
from manage_structure_supplement import connect,command,ROOT,PYTHON
from remote_gpu import upload_file

REMOTE='/root/autodl-tmp/consdag-compiler-early-sft128-20261129-v1'
LOCAL=ROOT/'outputs/compiler_early_sft_20261129_v1_local'
NEW_PY='/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python'


def deploy(client):
    assert json.loads((LOCAL/'cpu_preflight.json').read_text())['status']=='PASS'
    paths=list((ROOT/'src').glob('*.py'))
    paths += [ROOT/'scripts/research_followup'/n for n in ['compiler_early_sft.py',
        'compiler_early_signal_probe.py','compiler_early_pipeline.py','compiler_sampling_contract.py',
        'compiler_policy_loader.py','compiler_reward_components.py','compiler_reward_objective.py',
        'planner_grpo_core.py','common.py','require_common_runtime.py','audit_compiler_sampling_v3.py']]
    paths += [ROOT/'configs'/n for n in ['common_runtime_20261129.json',
        'compiler_early_sft_20261129_v1.json','compiler_early_probe_template_20261129_v1.json']]
    paths += [ROOT/'reports/compiler_early_sft_protocol_20261129_v1.md']
    hashes={p.relative_to(ROOT).as_posix():sha(p) for p in paths}
    panel=ROOT/'outputs/compiler_reward_separation_20261129_v3/panel/train.jsonl'
    hashes['reference_panel/train.jsonl']=sha(panel)
    with zipfile.ZipFile(LOCAL/'deployment.zip','x',zipfile.ZIP_DEFLATED) as z:
        for p in paths:z.write(p,p.relative_to(ROOT).as_posix())
        z.write(panel,'reference_panel/train.jsonl')
    reg=dict(utc=datetime.now(timezone.utc).isoformat(),sha256=hashes,
        archive_sha256=sha(LOCAL/'deployment.zip'))
    (LOCAL/'deployment_registration.json').write_text(json.dumps(reg,indent=2))
    command(client,[PYTHON,'-c','from pathlib import Path;Path('+repr(REMOTE)+').mkdir(exist_ok=False)'])
    with client.open_sftp() as sftp:
        for name in ['deployment.zip','deployment_registration.json']:
            upload_file(sftp,LOCAL/name,REMOTE+'/'+name)
    code='''
import json,hashlib,zipfile
from pathlib import Path
p=Path(REMOTE);reg=json.loads((p/'deployment_registration.json').read_text())
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(p/'deployment.zip')==reg['archive_sha256']
with zipfile.ZipFile(p/'deployment.zip') as z:
    assert set(z.namelist())==set(reg['sha256'])
    assert all((p/n).resolve().is_relative_to(p.resolve()) for n in z.namelist())
    z.extractall(p)
for n,h in reg['sha256'].items():assert digest(p/n)==h,n
(p/'models').mkdir();(p/'data').mkdir()
(p/'models/Qwen3-0.6B').symlink_to('/root/ConsDagV6Frozen/models/Qwen3-0.6B',target_is_directory=True)
(p/'data/processed_v5').symlink_to('/root/ConsDagV5/data/processed_v5',target_is_directory=True)
cfg=json.loads((p/'configs/compiler_early_sft_20261129_v1.json').read_text())
assert digest(p/cfg['data'])==cfg['train_sha256']
assert digest(p/cfg['model']/'model.safetensors')==cfg['model_sha256']
assert digest(p/cfg['model']/'tokenizer.json')==cfg['tokenizer_sha256']
print(json.dumps(dict(status='PASS',files=len(reg['sha256']),data_model_matched=True)))
'''
    result=command(client,[PYTHON,'-c','REMOTE='+repr(REMOTE)+'\n'+code])
    (LOCAL/'deployment_check.json').write_text(result);print(result)


def start(client):
    assert json.loads((LOCAL/'deployment_check.json').read_text())['status']=='PASS'
    reg=json.loads((LOCAL/'deployment_registration.json').read_text())
    for name,digest in reg['sha256'].items():
        path=ROOT/name if not name.startswith('reference_panel/') else ROOT/'outputs/compiler_reward_separation_20261129_v3/panel/train.jsonl'
        assert sha(path)==digest,name
    code='''
import json,subprocess
from pathlib import Path
p=Path(REMOTE);assert not (p/'launch.json').exists()
f=(p/'pipeline.log').open('x')
child=subprocess.Popen([NEW_PY,'-u',str(p/'scripts/research_followup/compiler_early_pipeline.py')],
    cwd=p,stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)
result=dict(pid=child.pid)
(p/'launch.json').write_text(json.dumps(result));print(json.dumps(result))
'''
    result=command(client,[PYTHON,'-c','REMOTE='+repr(REMOTE)+'\nNEW_PY='+repr(NEW_PY)+'\n'+code])
    (LOCAL/'launch.json').write_text(result);print(result)


def status(client):
    code='''
import json,subprocess
from pathlib import Path
p=Path(REMOTE);result={}
for n in ['pipeline_state.json','gpu_lock_receipt.json','results/sft/metadata.json',
    'results/sft/failure.json','results/probe/summary.json','results/probe/completion.json','results/probe/failure.json']:
    result[n]=json.loads((p/n).read_text()) if (p/n).exists() else None
for n in ['sft.log','probe.log','pipeline.log']:
    result[n]=(p/n).read_text(errors='replace')[-1200:] if (p/n).exists() else None
for n in ['results/sft/steps.jsonl','results/probe/groups.jsonl']:
    result[n+'_count']=len((p/n).read_text().splitlines()) if (p/n).exists() else 0
result['gpu']=subprocess.check_output(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used','--format=csv,noheader'],text=True)
print(json.dumps(result))
'''
    result=json.loads(command(client,[PYTHON,'-c','REMOTE='+repr(REMOTE)+'\n'+code]))
    (LOCAL/'status.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['deploy','start','status']);args=p.parse_args()
    with connect() as client:{'deploy':deploy,'start':start,'status':status}[args.operation](client)
