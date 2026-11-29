"""Deploy and observe the frozen same-host 0.6B four-arm comparison."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import zipfile

from manage_structure_supplement import connect,command,ROOT,PYTHON
from remote_gpu import upload_file

REMOTE='/root/autodl-tmp/consdag-compiler-reward-separation-early128-20261129-v1'
LOCAL=ROOT/'outputs/compiler_reward_separation_20261129_early128_v1_server'
NEW_PY='/root/autodl-tmp/consdag-envs/py310-torch251-cu124-v1/bin/python'
RESULT='outputs/compiler_reward_separation_20261129_early128_v1'


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def deploy(client):
    assert LOCAL.is_dir() and not (LOCAL/'deployment.zip').exists()
    assert json.loads((LOCAL/'preflight.json').read_text())['status']=='PASS'
    paths=list((ROOT/'src').glob('*.py'))
    paths += [ROOT/'scripts/research_followup'/n for n in ['compiler_reward_components.py','compiler_reward_objective.py',
        'compiler_reward_train_v3.py','compiler_reward_runner_early128_v1.py','audit_compiler_reward.py','audit_compiler_reward_early128_v1.py',
        'audit_compiler_sampling_v3.py','compiler_policy_loader.py','compiler_sampling_contract.py','require_common_runtime.py',
        'planner_grpo_core.py','reward_separation_objective.py','common.py','server_compiler_early128_v1_wrapper.py']]
    paths += [ROOT/'configs/common_runtime_20261129.json',ROOT/'configs/compiler_reward_separation_20261129_early128_v1.json',
        ROOT/'reports/compiler_reward_separation_protocol_20261129_early128_v1.md',ROOT/'tests/test_compiler_reward_separation.py']
    hashes={p.relative_to(ROOT).as_posix():sha(p) for p in paths}
    panel=list((ROOT/'outputs/compiler_reward_separation_20261129_v3/panel').glob('*.jsonl'))
    assert len(panel)==4
    for p in panel:hashes['reference_panel/'+p.name]=sha(p)
    archive=LOCAL/'deployment.zip'
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED) as z:
        for p in paths:z.write(p,p.relative_to(ROOT).as_posix())
        for p in panel:z.write(p,'reference_panel/'+p.name)
    reg=dict(utc=datetime.now(timezone.utc).isoformat(),sha256=hashes,archive_sha256=sha(archive))
    (LOCAL/'deployment_registration.json').write_text(json.dumps(reg,indent=2),encoding='utf8')
    command(client,[PYTHON,'-c','from pathlib import Path;Path('+repr(REMOTE)+').mkdir(exist_ok=False)'])
    with client.open_sftp() as sftp:
        upload_file(sftp,archive,REMOTE+'/deployment.zip')
        upload_file(sftp,LOCAL/'deployment_registration.json',REMOTE+'/deployment_registration.json')
        upload_file(sftp,LOCAL/'initialization_metadata.json',REMOTE+'/initialization_metadata.json')
    code='\n'.join(['import json,hashlib,zipfile,shutil','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'reg=json.loads((p/"deployment_registration.json").read_text())',
        'assert hashlib.sha256((p/"deployment.zip").read_bytes()).hexdigest()==reg["archive_sha256"]',
        'with zipfile.ZipFile(p/"deployment.zip") as z:',
        ' assert set(z.namelist())==set(reg["sha256"])',
        ' assert all((p/n).resolve().is_relative_to(p.resolve()) for n in z.namelist())',
        ' z.extractall(p)',
        'for n,h in reg["sha256"].items(): assert hashlib.sha256((p/n).read_bytes()).hexdigest()==h,n',
        '(p/"models").mkdir();(p/"data").mkdir()',
        'model=Path("/root/ConsDagV6Frozen/models/Qwen3-0.6B");assert model.is_dir()',
        '(p/"models/Qwen3-0.6B").symlink_to(model,target_is_directory=True)',
        'data=Path("/root/ConsDagV5/data/processed_v5");assert data.is_dir()',
        '(p/"data/processed_v5").symlink_to(data,target_is_directory=True)',
        'out=p/'+repr(RESULT)+';out.mkdir(parents=True)',
        'source=Path("/root/autodl-tmp/consdag-compiler-early-sft128-20261129-v1/results/sft")',
        'shutil.copytree(source/"adapter",out/"initial_adapter")',
        'meta=json.loads((p/"initialization_metadata.json").read_text())',
        'assert json.loads((source/"metadata.json").read_text())==meta["training_metadata"]',
        'probe=source.parent/"probe_retry_pathfix"',
        'assert json.loads((probe/"completion.json").read_text())["status"]=="complete_replay_verified"',
        'assert json.loads((probe/"summary.json").read_text())["suggest_full_factorial_grpo"]',
        'shutil.copyfile(p/"initialization_metadata.json",out/"initial_metrics.json")',
        'cfg=json.loads((p/"configs/compiler_reward_separation_20261129_early128_v1.json").read_text())',
        'for n,h in cfg["initial_source_sha256"].items(): assert hashlib.sha256((out/n).read_bytes()).hexdigest()==h,n',
        'print(json.dumps(dict(status="PASS",source_files=len(reg["sha256"]),initial_hashes_match=True)))'])
    result=command(client,[PYTHON,'-c',code]);(LOCAL/'deployment_check.json').write_text(result,encoding='utf8');print(result)


def start(client):
    reg=json.loads((LOCAL/'deployment_registration.json').read_text())
    for n,digest in reg['sha256'].items():
        path=ROOT/n if not n.startswith('reference_panel/') else ROOT/'outputs/compiler_reward_separation_20261129_v3/panel'/Path(n).name
        assert sha(path)==digest,n
    code='\n'.join(['import json,subprocess','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'assert not (p/"launch.json").exists()',
        'f=(p/"wrapper.log").open("x")',
        'child=subprocess.Popen(['+repr(NEW_PY)+',str(p/"scripts/research_followup/server_compiler_early128_v1_wrapper.py")],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    result=command(client,[PYTHON,'-c',code]);(LOCAL/'launch.json').write_text(result,encoding='utf8');print(result)


def status(client):
    code='\n'.join(['import json,subprocess','from pathlib import Path','p=Path('+repr(REMOTE)+')','r={}',
        'out=p/'+repr(RESULT),
        'r["lock_record"]=json.loads((p/"lock_record.json").read_text()) if (p/"lock_record.json").exists() else None',
        'for n in ["registration.json","smoke.json","results/state.json","results/completion.json","audit.json","sampling_audit.json"]:',
        ' r[n]=json.loads((out/n).read_text()) if (out/n).exists() else None',
        'for n in ["prepare.log","smoke.log","run.log","wrapper.log"]:',
        ' r[n]=(p/n).read_text(errors="replace")[-1800:] if (p/n).exists() else None',
        'r["calls"]=sum(1 for _ in (out/"results/calls.jsonl").open()) if (out/"results/calls.jsonl").exists() else 0',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used,memory.total","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    value=json.loads(command(client,[PYTHON,'-c',code]));(LOCAL/'status.json').write_text(json.dumps(value,indent=2),encoding='utf8')
    print(json.dumps({k:v for k,v in value.items() if k!='registration.json'},indent=2))


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['deploy','start','status']);a=p.parse_args()
    with connect() as client:{'deploy':deploy,'start':start,'status':status}[a.operation](client)
