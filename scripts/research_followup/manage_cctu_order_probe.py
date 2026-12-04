"""Deploy and retrieve the pre-registered external order diagnostic."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import shlex
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
from remote_gpu import connect,upload_file,download_tree,digest,remote_digest

REMOTE='/root/consdag_audits/cctu-order-binding-qwen3-4b-20261128-v1'
LOCAL=ROOT/'outputs/cctu_feasibility_20261128_v1'
PYTHON='/root/miniconda3/bin/python'

def command(client,args):
    _,out,err=client.exec_command(shlex.join(args))
    stdout=out.read().decode('utf8','replace');stderr=err.read().decode('utf8','replace')
    code=out.channel.recv_exit_status()
    if code:raise RuntimeError(f'exit {code}: {stdout[-1000:]} {stderr[-1800:]}')
    return stdout

def deploy(client,sftp):
    sftp.mkdir(REMOTE)
    paths={n:n for n in ['scripts/research_followup/cctu_order_probe.py','scripts/research_followup/cctu_order_waiter.py',
        'reports/cctu_order_probe_protocol_20261128.md','reports/cctu_evidence_control_protocol_20261128.md',
        'reports/cctu_prospective_control_protocol_20261128.md']}
    for name in ['panel.jsonl','manifest.json']:
        paths[(PANEL_LOCAL/name).relative_to(ROOT).as_posix()]='panel/'+name
    with redirect_stdout(io.StringIO()):
        for local,remote in paths.items():upload_file(sftp,ROOT/local,REMOTE+'/'+remote)
    extra=['--paired'] if PROSPECTIVE else ['--evidence'] if EVIDENCE else []
    preflight=command(client,['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1','HF_HUB_OFFLINE=1','TRANSFORMERS_OFFLINE=1',PYTHON,
        REMOTE+'/scripts/research_followup/cctu_order_probe.py','run','--panel',REMOTE+'/panel','--out',REMOTE+'/preflight','--prepare-only']+extra)
    code='\n'.join(['import subprocess,json','from pathlib import Path',f'p=Path({REMOTE!r})',
        'log=(p/"run.log").open("x")',
        f'child=subprocess.Popen({[PYTHON,REMOTE+"/scripts/research_followup/cctu_order_waiter.py"]+extra!r},stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    launch=json.loads(command(client,[PYTHON,'-c',code]))
    record=dict(utc=datetime.now(timezone.utc).isoformat(),remote=REMOTE,preflight=preflight,launch=launch,
        files={local:digest(ROOT/local) for local in paths},gold_labels_uploaded=False)
    (LOCAL/'deployment.json').write_text(json.dumps(record,indent=2),encoding='utf8')
    with zipfile.ZipFile(LOCAL/'deployed_sources.zip','x',zipfile.ZIP_DEFLATED) as z:
        for name in paths:z.write(ROOT/name,name)
    print(json.dumps(record,indent=2))

def status(client):
    code='\n'.join(['import json,subprocess','from pathlib import Path',f'p=Path({REMOTE!r})',
        'r={n:json.loads((p/n).read_text()) if (p/n).exists() else None for n in ["state.json","results/completion.json"]}',
        'f=p/"results/calls.jsonl";r["calls"]=sum(1 for _ in f.open()) if f.exists() else 0',
        'r["log_tail"]=(p/"run.log").read_text()[-1400:] if (p/"run.log").exists() else ""',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    result=json.loads(command(client,[PYTHON,'-c',code]));(LOCAL/'status.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2))

def fetch(client,sftp):
    with redirect_stdout(io.StringIO()):download_tree(sftp,REMOTE+'/results',LOCAL/'run_results')
    hashes={}
    for p in (LOCAL/'run_results').rglob('*'):
        if p.is_file():
            rel=p.relative_to(LOCAL/'run_results').as_posix();expected=remote_digest(sftp,REMOTE+'/results/'+rel)
            assert digest(p)==expected,rel;hashes[rel]=expected
    (LOCAL/'receipt.json').write_text(json.dumps(hashes,indent=2));print(json.dumps(dict(verified_files=len(hashes))))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('op',choices=['deploy','status','fetch']);p.add_argument('--evidence',action='store_true');p.add_argument('--prospective',action='store_true');a=p.parse_args()
    EVIDENCE=a.evidence;PROSPECTIVE=a.prospective
    PANEL_LOCAL=ROOT/'outputs/cctu_feasibility_20261128_v1/frozen_panel'
    if EVIDENCE:
        REMOTE='/root/consdag_audits/cctu-evidence-lines-qwen3-4b-20261128-v1'
        LOCAL=ROOT/'outputs/cctu_evidence_control_20261128_v1';LOCAL.mkdir(parents=True,exist_ok=True)
    if PROSPECTIVE:
        REMOTE='/root/consdag_audits/cctu-prospective-evidence-qwen3-4b-20261128-v1'
        LOCAL=ROOT/'outputs/cctu_prospective_control_20261128_v1';LOCAL.mkdir(parents=True,exist_ok=True)
        PANEL_LOCAL=LOCAL/'frozen_panel'
    with connect() as client,client.open_sftp() as sftp:
        if a.op=='deploy':deploy(client,sftp)
        elif a.op=='fetch':fetch(client,sftp)
        else:status(client)
