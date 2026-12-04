"""Deploy isolated source-verified CUDA smoke and inspect saved model assets."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

from manage_structure_supplement import connect,command,ROOT,PYTHON
from remote_gpu import upload_file

REMOTE='/root/autodl-tmp/consdag-real-model-parity-20261129-v1'
LOCAL=ROOT/'outputs/environment_alignment_20261129_v1'
NEW_PY='/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python'


def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def assets(client):
    code='''import json,hashlib
from pathlib import Path
root=Path('/root/ConsDagV6Frozen')
def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for b in iter(lambda:f.read(8*1024*1024),b''):h.update(b)
 return h.hexdigest()
r={}
for size in ['0.6B','4B']:
 model=root/'models'/('Qwen3-'+size)
 output=root/'outputs/e1'/('Qwen3-'+size+'-v5-seed42')
 adapter=output/'adapter'
 assert model.is_dir() and adapter.is_dir(),(model,adapter)
 item=dict(model=str(model),output=str(output),adapter=str(adapter),model_files={},adapter_files={})
 for p in model.iterdir():
  if p.is_file() and (p.suffix in ['.json','.safetensors','.txt'] or p.name=='merges.txt'):
   item['model_files'][p.name]=dict(bytes=p.stat().st_size,sha256=sha(p))
 for p in adapter.iterdir():
  if p.is_file():item['adapter_files'][p.name]=dict(bytes=p.stat().st_size,sha256=sha(p))
 item['metadata_files']={}
 for p in output.iterdir():
  if p.is_file() and p.suffix=='.json':item['metadata_files'][p.name]=dict(bytes=p.stat().st_size,sha256=sha(p))
 metrics=output/'metrics.json'
 item['metrics']=json.loads(metrics.read_text()) if metrics.exists() else None
 r[size]=item
print(json.dumps(r))
'''
    value=json.loads(command(client,[PYTHON,'-c',code]))
    (LOCAL/'server_model_assets.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps({k:dict(model=v['model'],adapter=v['adapter'],model_files=len(v['model_files']),metadata_files=v['metadata_files']) for k,v in value.items()},indent=2))


def launch(client):
    command(client,[PYTHON,'-c','from pathlib import Path;Path('+repr(REMOTE)+').mkdir(exist_ok=False)'])
    names=['common_gpu_model_smoke.py','server_common_gpu_smoke_wrapper.py','planner_grpo_core.py','compiler_policy_loader.py','compiler_sampling_contract.py','require_common_runtime.py']
    paths=[ROOT/'scripts/research_followup'/n for n in names]
    paths += [ROOT/'src'/n for n in ['run_e1.py','run_v6_relay.py','dataset_v5_spec.py','dataset_v4_spec.py']]
    paths += [ROOT/'configs/common_runtime_20261129.json']
    hashes={p.relative_to(ROOT).as_posix():sha(p) for p in paths}
    hashes['same_row.json']=sha(LOCAL/'same_row.json')
    with client.open_sftp() as sftp:
        for p in paths:upload_file(sftp,p,REMOTE+'/'+p.relative_to(ROOT).as_posix())
        upload_file(sftp,LOCAL/'same_row.json',REMOTE+'/same_row.json')
    record=dict(utc=datetime.now(timezone.utc).isoformat(),source_sha256=hashes)
    (LOCAL/'server_cuda_deploy.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    code='\n'.join(['import subprocess,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'f=(p/"wrapper.log").open("x")',
        'child=subprocess.Popen(['+repr(NEW_PY)+',str(p/"scripts/research_followup/server_common_gpu_smoke_wrapper.py")],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    value=json.loads(command(client,[PYTHON,'-c',code]))
    (LOCAL/'server_cuda_launch.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps(value))


def status(client):
    code='\n'.join(['import json','from pathlib import Path','p=Path('+repr(REMOTE)+')','r={}',
        'for n in ["results/lock_record.json","results/cuda_smoke_server.json"]:',
        ' r[n]=json.loads((p/n).read_text()) if (p/n).exists() else None',
        'for n in ["wrapper.log","results/run.log"]:',
        ' r[n]=(p/n).read_text(errors="replace")[-2500:] if (p/n).exists() else None',
        'print(json.dumps(r))'])
    value=json.loads(command(client,[PYTHON,'-c',code]))
    (LOCAL/'server_cuda_status.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    for key,name in [('results/lock_record.json','server_cuda_lock_record.json'),('results/cuda_smoke_server.json','cuda_smoke_server.json')]:
        if value[key]:(LOCAL/name).write_text(json.dumps(value[key],indent=2),encoding='utf8')
    print(json.dumps({k:(dict(status=v['status'],gpu=v.get('gpu'),changed_tensors=v.get('changed_tensors')) if k=='results/cuda_smoke_server.json' and v else v) for k,v in value.items()},indent=2))


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['assets','launch','status']);a=p.parse_args()
    with connect() as client:{'assets':assets,'launch':launch,'status':status}[a.operation](client)
