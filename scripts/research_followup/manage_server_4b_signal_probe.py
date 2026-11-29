"""Source-verified deployment and monitoring for the bounded 4B signal census."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import zipfile

from manage_structure_supplement import connect,command,ROOT,PYTHON
from remote_gpu import upload_file

REMOTE='/root/autodl-tmp/consdag-compiler-4b-signal-probe-20261129-v1'
LOCAL=ROOT/'outputs/compiler_4b_signal_probe_20261129_v1'
NEW_PY='/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python'


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def deploy(client):
    LOCAL.mkdir(exist_ok=False)
    paths=list((ROOT/'src').glob('*.py'))
    paths += [ROOT/'scripts/research_followup'/n for n in [
        'compiler_signal_probe.py','compiler_sampling_contract.py','compiler_policy_loader.py',
        'compiler_reward_components.py','compiler_reward_objective.py','planner_grpo_core.py',
        'common.py','require_common_runtime.py','audit_compiler_sampling_v3.py','server_4b_signal_probe_wrapper.py']]
    paths += [ROOT/'configs/common_runtime_20261129.json',ROOT/'configs/compiler_4b_signal_probe_20261129_v1.json',
              ROOT/'reports/compiler_4b_signal_probe_protocol_20261129_v1.md']
    hashes={p.relative_to(ROOT).as_posix():sha(p) for p in paths}
    panel=ROOT/'outputs/compiler_reward_separation_20261129_v2/panel/train.jsonl'
    cfg=json.loads((ROOT/'configs/compiler_4b_signal_probe_20261129_v1.json').read_text())
    assert sha(panel)==cfg['panel_sha256']
    hashes['panel/train.jsonl']=sha(panel)
    archive=LOCAL/'deployment.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for p in paths:z.write(p,p.relative_to(ROOT).as_posix())
        z.write(panel,'panel/train.jsonl')
    reg=dict(utc=datetime.now(timezone.utc).isoformat(),sha256=hashes,archive_sha256=sha(archive))
    (LOCAL/'registration.json').write_text(json.dumps(reg,indent=2),encoding='utf8')
    command(client,[PYTHON,'-c','from pathlib import Path;Path('+repr(REMOTE)+').mkdir(exist_ok=False)'])
    with client.open_sftp() as sftp:
        upload_file(sftp,archive,REMOTE+'/deployment.zip')
        upload_file(sftp,LOCAL/'registration.json',REMOTE+'/registration.json')
    code='\n'.join(['import json,hashlib,zipfile','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'reg=json.loads((p/"registration.json").read_text())',
        'assert hashlib.sha256((p/"deployment.zip").read_bytes()).hexdigest()==reg["archive_sha256"]',
        'with zipfile.ZipFile(p/"deployment.zip") as z:',
        ' assert set(z.namelist())==set(reg["sha256"])',
        ' assert all((p/n).resolve().is_relative_to(p.resolve()) for n in z.namelist())',
        ' z.extractall(p)',
        'for n,h in reg["sha256"].items(): assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h,n',
        'print(json.dumps(dict(source_files=len(reg["sha256"]),status="PASS")))'])
    print(command(client,[PYTHON,'-c',code]))


def preflight(client):
    check='\n'.join(['import sys,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'sys.path.insert(0,str(p/"scripts/research_followup"))',
        'from require_common_runtime import verify_runtime',
        'from compiler_signal_probe import validate_panel',
        'from common import read_rows,sha',
        'cfg=json.loads((p/"configs/compiler_4b_signal_probe_20261129_v1.json").read_text())',
        'verify_runtime(p/"configs/common_runtime_20261129.json")',
        'train=Path("/root/ConsDagV5/data/processed_v5/train.jsonl")',
        'assert sha(train)==cfg["train_data_sha256"]',
        'assert sha(p/"panel/train.jsonl")==cfg["panel_sha256"]',
        'validate_panel(read_rows(p/"panel/train.jsonl"),read_rows(train),cfg)',
        'print(json.dumps(dict(status="PASS",panel_rows=cfg["train_rows"],runtime="matched")))'])
    check_result=command(client,['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1',NEW_PY,'-c',check])
    (LOCAL/'server_cpu_preflight.json').write_text(check_result,encoding='utf8')
    print(check_result)


def amend_train_path(client):
    name='scripts/research_followup/server_4b_signal_probe_wrapper.py'
    prior=json.loads((LOCAL/'registration.json').read_text())
    amended=dict(prior)
    amended['sha256']=dict(prior['sha256'])
    amended['sha256'][name]=sha(ROOT/name)
    amended['amendment']=dict(reason='Preflight found v5 training data under /root/ConsDagV5, not /root/ConsDagV6Frozen; only wrapper path changed, no GPU run started.',
        utc=datetime.now(timezone.utc).isoformat(),previous_wrapper_sha256=prior['sha256'][name],
        previous_registration_sha256=sha(LOCAL/'registration.json'))
    code='\n'.join(['import hashlib','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'assert not (p/"launch.json").exists() and not (p/"results").exists()',
        'assert hashlib.sha256((p/"registration.json").read_bytes()).hexdigest()=='+repr(sha(LOCAL/'registration.json')),
        'assert hashlib.sha256((p/'+repr(name)+').read_bytes()).hexdigest()=='+repr(prior['sha256'][name]),
        '(p/"registration_initial_preflight_failed.json").write_bytes((p/"registration.json").read_bytes())',
        '(p/"wrapper_initial_preflight_failed.py").write_bytes((p/'+repr(name)+').read_bytes())',
        'print("preserved_before_start")'])
    print(command(client,[PYTHON,'-c',code]))
    (LOCAL/'registration_initial_preflight_failed.json').write_bytes((LOCAL/'registration.json').read_bytes())
    (LOCAL/'registration.json').write_text(json.dumps(amended,indent=2),encoding='utf8')
    with client.open_sftp() as sftp:
        upload_file(sftp,ROOT/name,REMOTE+'/'+name)
        upload_file(sftp,LOCAL/'registration.json',REMOTE+'/registration.json')
    preflight(client)


def start(client):
    assert json.loads((LOCAL/'server_cpu_preflight.json').read_text())['status']=='PASS'
    reg=json.loads((LOCAL/'registration.json').read_text())
    for n,digest in reg['sha256'].items():
        path=(ROOT/n) if n!='panel/train.jsonl' else ROOT/'outputs/compiler_reward_separation_20261129_v2/panel/train.jsonl'
        assert sha(path)==digest,n
    code='\n'.join(['import json,subprocess','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'assert not (p/"launch.json").exists()',
        'f=(p/"wrapper.log").open("x")',
        'child=subprocess.Popen(['+repr(NEW_PY)+',str(p/"scripts/research_followup/server_4b_signal_probe_wrapper.py")],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    result=command(client,[PYTHON,'-c',code]);(LOCAL/'launch.json').write_text(result,encoding='utf8');print(result)


def status(client):
    code='\n'.join(['import json,subprocess','from pathlib import Path','p=Path('+repr(REMOTE)+')','r={}',
        'for n in ["lock_record.json","results/registration.json","results/completion.json","results/summary.json","results/failure.json","results/sampling_scores_canary.json"]:',
        ' r[n]=json.loads((p/n).read_text()) if (p/n).exists() else None',
        'for n in ["run.log","wrapper.log"]:',
        ' r[n]=(p/n).read_text(errors="replace")[-2000:] if (p/n).exists() else None',
        'for n in ["results/rollouts.jsonl","results/groups.jsonl"]:',
        ' r[n+"_count"]=sum(1 for _ in (p/n).open()) if (p/n).exists() else 0',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used,memory.total","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    value=json.loads(command(client,[PYTHON,'-c',code]));(LOCAL/'status.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in value.items() if k!='results/registration.json' and k!='lock_record.json'},indent=2))


def fetch(client):
    code='\n'.join(['import json,hashlib','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'assert json.loads((p/"lock_record.json").read_text())["status"]=="PASS"',
        'assert json.loads((p/"results/completion.json").read_text())["status"]=="complete_replay_verified"',
        'files=[x for x in (p/"results").iterdir() if x.is_file()]+[p/"lock_record.json",p/"run.log",p/"wrapper.log"]',
        'print(json.dumps({str(x.relative_to(p)):hashlib.sha256(x.read_bytes()).hexdigest() for x in files}))'])
    manifest=json.loads(command(client,[PYTHON,'-c',code]))
    destination=LOCAL/'downloaded';destination.mkdir(exist_ok=False)
    with client.open_sftp() as sftp:
        for name,digest in manifest.items():
            path=destination/name;path.parent.mkdir(exist_ok=True)
            sftp.get(REMOTE+'/'+name,str(path));assert sha(path)==digest,name
    (LOCAL/'download_manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf8')
    print(json.dumps(dict(status='PASS',verified_files=len(manifest),destination=str(destination))))


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['deploy','amend_train_path','preflight','start','status','fetch']);a=p.parse_args()
    with connect() as client:{'deploy':deploy,'amend_train_path':amend_train_path,'preflight':preflight,'start':start,'status':status,'fetch':fetch}[a.operation](client)
