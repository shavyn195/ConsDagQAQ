"""Deploy and observe an additive retry without overwriting the frozen experiment."""
import argparse
import json
from common import sha
from manage_structure_supplement import connect, command
from manage_compiler_early_pipeline import ROOT, REMOTE, LOCAL, NEW_PY
from remote_gpu import upload_file


def start(client):
    source = ROOT / 'scripts/research_followup/retry_compiler_early_probe.py'
    destination = REMOTE + '/scripts/research_followup/' + source.name
    command(client, [NEW_PY, '-c', 'from pathlib import Path;assert not Path(' + repr(destination) + ').exists()'])
    with client.open_sftp() as sftp:
        upload_file(sftp, source, destination)
    command(client, [NEW_PY, '-c', 'import hashlib;from pathlib import Path;assert hashlib.sha256(Path(' +
                    repr(destination) + ').read_bytes()).hexdigest()==' + repr(sha(source))])
    check = command(client, [NEW_PY, destination, '--preflight-only'])
    (LOCAL / 'retry_preflight.json').write_text(check)
    assert json.loads(check)['status'] == 'PASS'
    code = '''
import json,subprocess
from pathlib import Path
p=Path(REMOTE);assert not (p/'probe_retry_launch.json').exists()
with (p/'probe_retry_runner.log').open('x') as log:
    child=subprocess.Popen([NEW_PY,'-u',SCRIPT],cwd=p,stdout=log,stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,start_new_session=True)
result=dict(pid=child.pid)
(p/'probe_retry_launch.json').write_text(json.dumps(result));print(json.dumps(result))
'''
    result = command(client, [NEW_PY, '-c', 'REMOTE=' + repr(REMOTE) + '\nNEW_PY=' + repr(NEW_PY) +
                             '\nSCRIPT=' + repr(destination) + '\n' + code])
    (LOCAL / 'retry_launch.json').write_text(result)
    print(result)


def status(client):
    code = '''
import json,subprocess
from datetime import datetime,timezone
from pathlib import Path
p=Path(REMOTE);result=dict(utc=datetime.now(timezone.utc).isoformat())
for n in ['probe_retry_state.json','probe_retry_amendment.json','results/probe_retry_pathfix/summary.json','results/probe_retry_pathfix/completion.json']:
    result[n]=json.loads((p/n).read_text()) if (p/n).exists() else None
for n in ['probe_retry.log','probe_retry_runner.log']:
    result[n]=(p/n).read_text(errors='replace')[-2000:] if (p/n).exists() else None
for n in ['groups','rollouts']:
    q=p/('results/probe_retry_pathfix/'+n+'.jsonl')
    result[n+'_count']=len(q.read_text().splitlines()) if q.exists() else 0
result['gpu']=subprocess.check_output(['nvidia-smi','--query-gpu=timestamp,utilization.gpu,memory.used','--format=csv,noheader'],text=True)
print(json.dumps(result))
'''
    result = command(client, [NEW_PY, '-c', 'REMOTE=' + repr(REMOTE) + '\n' + code])
    (LOCAL / 'retry_status.json').write_text(json.dumps(json.loads(result), indent=2))
    print(result)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('operation', choices=['start', 'status'])
    args = parser.parse_args()
    with connect() as client:
        {'start': start, 'status': status}[args.operation](client)
