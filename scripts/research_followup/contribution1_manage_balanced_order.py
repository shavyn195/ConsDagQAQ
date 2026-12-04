"""Deploy one bounded contribution-1 run; authentication stays in secure input."""
from contextlib import redirect_stdout
from datetime import datetime,timezone
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0,str(Path(__file__).parent))
from manage_structure_supplement import command,connect,PYTHON,ROOT
from remote_gpu import upload_file,download_tree,digest,remote_digest

REMOTE='/root/consdag_audits/train-category-coverage-order-stability-20261127-v1'
LOCAL=ROOT/'outputs/contribution1_balanced_schedule_20261127_v1'
CONFIG='configs/contribution1_balanced_schedule_20261127.json'


def paths():
    cfg=json.loads((ROOT/CONFIG).read_text())
    return [CONFIG,'configs/contribution1_fair_controls_20261126.json',cfg['independent_manifest'],cfg['independent_panel'],
        'tests/test_contribution1_fair_controls.py','tests/smoke_shared_planner_torch.py','tests/test_contribution1_balanced_schedule.py']+[
        'scripts/research_followup/'+n for n in ('contribution1_fair_controls.py','contribution1_balanced_order.py','contribution1_wait_balanced_order.py','contribution1_manage_balanced_order.py',
        'contribution1_balanced_schedule.py','common.py','fixed_planner.py','format_recovery.py','structure_supplement.py','shared_planner_sft.py',
        'matched_content_controls.py','planner_learning_probe.py','planner_reward_probe.py','audit_comparison_signal.py')]


def deploy(client,sftp):
    command(client,[PYTHON,'-c','from pathlib import Path; assert not Path('+repr(REMOTE)+').exists(), "Preserve prior run"'])
    sftp.mkdir(REMOTE)
    for name in paths():
        with redirect_stdout(io.StringIO()):upload_file(sftp,ROOT/name,REMOTE+'/'+name)
    env=['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1','CUBLAS_WORKSPACE_CONFIG=:4096:8','PYTHONHASHSEED=43','PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src',PYTHON]
    check='import runpy; m=runpy.run_path('+repr(REMOTE+'/tests/test_contribution1_fair_controls.py')+'); fs=[f for n,f in m.items() if n.startswith("test_")]; [f() for f in fs]; print("PASS",len(fs))'
    tests=command(client,env+['-c',check])
    extra='import runpy; m=runpy.run_path('+repr(REMOTE+'/tests/test_contribution1_balanced_schedule.py')+'); fs=[f for n,f in m.items() if n.startswith("test_")]; [f() for f in fs]; print("PASS schedule",len(fs))'
    tests+=command(client,env+['-c',extra])
    smoke=command(client,env+[REMOTE+'/tests/smoke_shared_planner_torch.py','--config',REMOTE+'/'+CONFIG])
    worker=[PYTHON,REMOTE+'/scripts/research_followup/contribution1_balanced_order.py','--root','/root/ConsDagV6Frozen','--config',REMOTE+'/'+CONFIG]
    preflight=command(client,env[:-1]+worker+['--out',REMOTE+'/preflight','--prepare-only'])
    args=[PYTHON,REMOTE+'/scripts/research_followup/contribution1_wait_balanced_order.py','--root','/root/ConsDagV6Frozen','--config',REMOTE+'/'+CONFIG,'--out',REMOTE+'/results']
    code='\n'.join(['import subprocess,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'log=(p/"run.log").open("x")','c=subprocess.Popen('+repr(args)+',stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=c.pid,args='+repr(args)+')))','print(json.dumps(dict(pid=c.pid)))'])
    launch=json.loads(command(client,['env','CUDA_VISIBLE_DEVICES=0','OMP_NUM_THREADS=1','CUBLAS_WORKSPACE_CONFIG=:4096:8','PYTHONHASHSEED=43','PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src',PYTHON,'-c',code]))
    LOCAL.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip','x',zipfile.ZIP_DEFLATED) as z:
        for name in paths():z.write(ROOT/name,name)
    receipt=dict(utc=datetime.now(timezone.utc).isoformat(),remote=REMOTE,tests=tests,torch_smoke=smoke,preflight=preflight,launch=launch,
        source_sha256={name:digest(ROOT/name) for name in paths()},budget_seconds=5400)
    (LOCAL/'deployment.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    print(json.dumps(receipt),flush=True)


def status(client,sftp):
    code='\n'.join(['import json,subprocess','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'r={n:json.loads((p/n).read_text()) if (p/n).exists() else None for n in ["launch.json","results/completion.json","results/failure.json","results/waiter_state.json"]}',
        'r["counts"]={}',
        'for n in ["calls.jsonl"]+[f"{cell}/{mode}_sft/train_steps.jsonl" for cell in ("calibration43","balanced42","balanced43") for mode in ("raw","contract")]:',
        ' f=p/"results"/n;r["counts"][n]=sum(1 for _ in f.open()) if f.exists() else 0',
        'r["log_tail"]=(p/"run.log").read_text()[-1200:] if (p/"run.log").exists() else ""',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    value=dict(utc=datetime.now(timezone.utc).isoformat(),**json.loads(command(client,[PYTHON,'-c',code])))
    LOCAL.mkdir(parents=True,exist_ok=True);(LOCAL/'status.json').write_text(json.dumps(value,indent=2),encoding='utf-8');print(json.dumps(value),flush=True)


def fetch(client,sftp):
    LOCAL.mkdir(parents=True,exist_ok=True)
    with redirect_stdout(io.StringIO()):download_tree(sftp,REMOTE+'/results',LOCAL/'results')
    receipt={}
    for f in (LOCAL/'results').rglob('*'):
        if f.is_file():
            relative=f.relative_to(LOCAL/'results').as_posix();expected=remote_digest(sftp,REMOTE+'/results/'+relative)
            assert digest(f)==expected,relative
            receipt[relative]=expected
    (LOCAL/'receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    print(json.dumps(dict(files_verified=len(receipt))),flush=True)


if __name__=='__main__':
    with connect() as client,client.open_sftp() as sftp:
        print('Ready: deploy, status, fetch, quit',flush=True)
        while True:
            op=input().strip()
            if op=='quit':break
            try:{'deploy':deploy,'status':status,'fetch':fetch}[op](client,sftp)
            except Exception as exc:print(json.dumps(dict(error=type(exc).__name__,message=str(exc))),flush=True)
