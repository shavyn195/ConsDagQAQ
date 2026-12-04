"""Management of the single frozen 28-case source-coverage confirmation."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime,timezone
import io
import json
import zipfile
import manage_cctu_order_probe as shared

shared.REMOTE='/root/consdag_audits/cctu-independent-joint-types-qwen3-4b-20261128-v1'
shared.LOCAL=shared.ROOT/'outputs/cctu_typed_extraction_20261128_v1'


def deploy(client,sftp):
    root=shared.ROOT;local=shared.LOCAL;remote=shared.REMOTE
    sftp.mkdir(remote)
    paths={n:n for n in ['scripts/research_followup/cctu_order_probe.py','scripts/research_followup/cctu_typed_runner.py',
        'scripts/research_followup/cctu_typed_waiter.py','reports/cctu_typed_extraction_protocol_20261128.md']}
    for name in ['panel.jsonl','manifest.json']:paths[(local/'frozen_panel'/name).relative_to(root).as_posix()]='panel/'+name
    with redirect_stdout(io.StringIO()):
        for source,target in paths.items():shared.upload_file(sftp,root/source,remote+'/'+target)
    for source,target in paths.items():assert shared.remote_digest(sftp,remote+'/'+target)==shared.digest(root/source)
    preflight=shared.command(client,['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1','HF_HUB_OFFLINE=1','TRANSFORMERS_OFFLINE=1',shared.PYTHON,
        remote+'/scripts/research_followup/cctu_typed_runner.py','run','--panel',remote+'/panel','--out',remote+'/preflight','--prepare-only'])
    with zipfile.ZipFile(local/'deployed_sources.zip','x',zipfile.ZIP_DEFLATED) as z:
        for name in paths:z.write(root/name,name)
        for name in ['scripts/research_followup/cctu_typed_extraction.py','scripts/research_followup/cctu_coverage_diagnostic.py']:z.write(root/name,name)
    code='\n'.join(['import subprocess,json','from pathlib import Path',f'p=Path({remote!r})','log=(p/"run.log").open("x")',
        f'child=subprocess.Popen({[shared.PYTHON,remote+"/scripts/research_followup/cctu_typed_waiter.py"]!r},stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    launch=json.loads(shared.command(client,[shared.PYTHON,'-c',code]))
    record=dict(utc=datetime.now(timezone.utc).isoformat(),remote=remote,launch=launch,preflight=preflight,files={source:shared.digest(root/source) for source in paths},gold_labels_uploaded=False,oracle_clauses_uploaded=False)
    (local/'deployment.json').write_text(json.dumps(record,indent=2),encoding='utf8');print(json.dumps(record,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('op',choices=['status','fetch']);a=p.parse_args()
    with shared.connect() as client,client.open_sftp() as sftp:
        if a.op=='deploy':deploy(client,sftp)
        elif a.op=='fetch':shared.fetch(client,sftp)
        else:shared.status(client)
