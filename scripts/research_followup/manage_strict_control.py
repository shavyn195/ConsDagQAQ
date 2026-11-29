"""Start/status the bounded strict-reward control on the existing server."""
import argparse
import json
import subprocess
from common import sha
from manage_structure_supplement import connect,command,ROOT
from manage_server_compiler_early128_v1 import REMOTE,NEW_PY
from remote_gpu import upload_file

LOCAL=ROOT/'outputs/compiler_strict_reward_fixed128_20261130_v1_local'
RESULT='outputs/compiler_strict_reward_fixed128_20261130_v1'
FILES=['scripts/research_followup/compiler_strict_control.py',
       'scripts/research_followup/compiler_strict_reward.py',
       'reports/compiler_strict_reward_protocol_20261130.md']


def start(client):
    assert not LOCAL.exists(), 'Preserve launch receipts; do not launch twice'
    local_py=ROOT/'.venv-consdag-4060-py310/Scripts/python.exe'
    check=subprocess.run([str(local_py),str(ROOT/FILES[0]),'--cpu-check'],capture_output=True,text=True,check=True)
    assert json.loads(check.stdout)['status']=='PASS'
    LOCAL.mkdir()
    (LOCAL/'cpu_check.json').write_text(check.stdout)
    registration=dict(sha256={name:sha(ROOT/name) for name in FILES})
    (LOCAL/'deployment.json').write_text(json.dumps(registration,indent=2))
    code='from pathlib import Path;p=Path('+repr(REMOTE)+');assert not (p/"strict_control_deployment.json").exists();assert not (p/'+repr(RESULT)+').exists()'
    command(client,[NEW_PY,'-c',code])
    with client.open_sftp() as sftp:
        for name in FILES:upload_file(sftp,ROOT/name,REMOTE+'/'+name)
        upload_file(sftp,LOCAL/'deployment.json',REMOTE+'/strict_control_deployment.json')
    check=command(client,[NEW_PY,REMOTE+'/'+FILES[0],'--preflight-only'])
    assert json.loads(check)['status']=='PASS'
    (LOCAL/'server_preflight.json').write_text(check)
    code='''
import json,subprocess
from datetime import datetime,timezone
from pathlib import Path
p=Path(REMOTE);assert not (p/'strict_control_launch.json').exists()
with (p/'strict_control.log').open('x') as log:
 child=subprocess.Popen([PY,'-u',str(p/SCRIPT)],cwd=p,stdout=log,stderr=subprocess.STDOUT,
     stdin=subprocess.DEVNULL,start_new_session=True)
r=dict(pid=child.pid,utc=datetime.now(timezone.utc).isoformat())
(p/'strict_control_launch.json').write_text(json.dumps(r));print(json.dumps(r))
'''
    raw=command(client,[NEW_PY,'-c','REMOTE='+repr(REMOTE)+'\nPY='+repr(NEW_PY)+'\nSCRIPT='+repr(FILES[0])+'\n'+code])
    (LOCAL/'launch.json').write_text(raw);print(raw)


def status(client):
    code='''
import json,subprocess
from datetime import datetime,timezone
from pathlib import Path
p=Path(REMOTE);o=p/RESULT;r=dict(utc=datetime.now(timezone.utc).isoformat())
for n in ['registration.json','lock_record.json','smoke.json','results/state.json','results/completion.json','audit.json','sampling_audit.json','failure.json']:
 r[n]=json.loads((o/n).read_text()) if (o/n).exists() else None
r['calls']=len((o/'results/calls.jsonl').read_text().splitlines()) if (o/'results/calls.jsonl').exists() else 0
r['arms']={}
for arm in ['merged_plain','separate_plain','merged_whiten','separate_whiten']:
 d=o/'results'/arm
 r['arms'][arm]={n:len((d/n).read_text().splitlines()) if (d/n).exists() else 0 for n in ['rollouts.jsonl','train_steps.jsonl']}
r['log']=(p/'strict_control.log').read_text(errors='replace')[-1500:] if (p/'strict_control.log').exists() else None
r['gpu']=subprocess.check_output(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used','--format=csv,noheader'],text=True)
print(json.dumps(r))
'''
    raw=command(client,[NEW_PY,'-c','REMOTE='+repr(REMOTE)+'\nRESULT='+repr(RESULT)+'\n'+code])
    LOCAL.mkdir(exist_ok=True)
    (LOCAL/'status.json').write_text(json.dumps(json.loads(raw),indent=2));print(raw)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['start','status']);args=p.parse_args()
    with connect() as client:{'start':start,'status':status}[args.operation](client)
