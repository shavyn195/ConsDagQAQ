"""Deploy bounded contribution 2 after contribution 1; secrets remain in secure input."""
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

REMOTE='/root/consdag_audits/contribution2-memory-critical-GRPO-20261126-v1'
LOCAL=ROOT/'outputs/contribution2_memory_grpo_20261126'
CONFIG='configs/contribution2_memory_grpo_20261126.json'


def paths():
    cfg=json.loads((ROOT/CONFIG).read_text())
    return [CONFIG,cfg['independent_panel'],'tests/test_contribution2_rewards.py','tests/test_contribution2_memory.py',
        'tests/smoke_planner_grpo_torch.py']+['scripts/research_followup/'+n for n in (
        'contribution2_memory_grpo.py','contribution2_memory.py','contribution2_rewards.py','contribution2_train_arm.py',
        'contribution2_wait.py','contribution2_manage_memory_grpo.py','common.py','fixed_planner.py','structure_supplement.py',
        'format_recovery.py','shared_planner_sft.py','planner_reward_probe.py','planner_learning_probe.py','audit_comparison_signal.py',
        'planner_grpo_core.py','memory_consumption_control.py','memory_workflow_probe.py')]


def deploy(client,sftp):
    sftp.mkdir(REMOTE)
    for name in paths():
        with redirect_stdout(io.StringIO()):upload_file(sftp,ROOT/name,REMOTE+'/'+name)
    env=['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1','PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src',PYTHON]
    tests={}
    for name in ('test_contribution2_rewards.py','test_contribution2_memory.py'):
        code='import runpy; m=runpy.run_path('+repr(REMOTE+'/tests/'+name)+'); fs=[f for n,f in m.items() if n.startswith("test_")]; [f() for f in fs]; print("PASS",len(fs))'
        tests[name]=command(client,env+['-c',code])
    smoke=command(client,env+[REMOTE+'/tests/smoke_planner_grpo_torch.py'])
    preflight=command(client,env+[REMOTE+'/scripts/research_followup/contribution2_memory_grpo.py','--root','/root/ConsDagV6Frozen',
        '--config',REMOTE+'/'+CONFIG,'--out',REMOTE+'/preflight','--prepare-only'])
    args=[PYTHON,REMOTE+'/scripts/research_followup/contribution2_wait.py','--root','/root/ConsDagV6Frozen','--out',REMOTE+'/results','--config',REMOTE+'/'+CONFIG]
    code='\n'.join(['import subprocess,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'log=(p/"run.log").open("x")','c=subprocess.Popen('+repr(args)+',stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=c.pid,args='+repr(args)+')))','print(json.dumps(dict(waiter_pid=c.pid)))'])
    launch=json.loads(command(client,[PYTHON,'-c',code]))
    LOCAL.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip','w',zipfile.ZIP_DEFLATED) as z:
        for name in paths():z.write(ROOT/name,name)
    receipt=dict(utc=datetime.now(timezone.utc).isoformat(),remote=REMOTE,tests=tests,torch_smoke=smoke,preflight=preflight,launch=launch,
        source_sha256={name:digest(ROOT/name) for name in paths()},active_seconds_cap=5400,wait_seconds_cap=10800)
    (LOCAL/'deployment.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps(receipt),flush=True)


def status(client,sftp):
    code='\n'.join(['import json,subprocess','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'r={n:json.loads((p/n).read_text()) if (p/n).exists() else None for n in ["launch.json","results/waiter_state.json","results/completion.json"]}',
        'r["counts"]={}',
        'for n in ["calls.jsonl","memory/calls.jsonl","fraction/train_steps.jsonl","critical_first/train_steps.jsonl"]:',
        ' f=p/"results"/n;r["counts"][n]=sum(1 for _ in f.open()) if f.exists() else 0',
        'r["log_tail"]=(p/"run.log").read_text()[-1600:] if (p/"run.log").exists() else ""',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    result=dict(utc=datetime.now(timezone.utc).isoformat(),**json.loads(command(client,[PYTHON,'-c',code])))
    LOCAL.mkdir(parents=True,exist_ok=True);(LOCAL/'status.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result),flush=True)


def fetch(client,sftp):
    LOCAL.mkdir(parents=True,exist_ok=True)
    with redirect_stdout(io.StringIO()):download_tree(sftp,REMOTE+'/results',LOCAL/'results')
    receipt={}
    for f in (LOCAL/'results').rglob('*'):
        if f.is_file():
            name=f.relative_to(LOCAL/'results').as_posix();expected=remote_digest(sftp,REMOTE+'/results/'+name)
            assert digest(f)==expected,name
            receipt[name]=expected
    (LOCAL/'receipt.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8');print(json.dumps(dict(files_verified=len(receipt))),flush=True)


if __name__=='__main__':
    with connect() as client,client.open_sftp() as sftp:
        print('Ready: deploy, status, fetch, quit',flush=True)
        while True:
            op=input().strip()
            if op=='quit':break
            try:{'deploy':deploy,'status':status,'fetch':fetch}[op](client,sftp)
            except Exception as exc:print(json.dumps(dict(error=type(exc).__name__,message=str(exc))),flush=True)
