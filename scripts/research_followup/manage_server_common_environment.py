"""Manage only the isolated common runtime setup; no existing GPU job changes."""
import argparse
import json
from pathlib import Path
from manage_structure_supplement import connect,command,PYTHON,ROOT

REMOTE='/root/autodl-tmp/consdag-environment-alignment-20261129-v1'
LOCAL=ROOT/'outputs/environment_alignment_20261129_v1'

def launch(client):
    command(client,[PYTHON,'-c','from pathlib import Path;Path('+repr(REMOTE)+').mkdir(parents=True,exist_ok=False)'])
    with client.open_sftp() as sftp:
        for name in ['setup_server_common_environment.py','environment_parity_probe.py']:
            sftp.put(str(Path(__file__).with_name(name)),REMOTE+'/'+name)
    code='\n'.join(['import subprocess,json','from pathlib import Path','p=Path('+repr(REMOTE)+')',
        'f=(p/"setup.log").open("x")',
        'child=subprocess.Popen(["/root/miniconda3/bin/python",str(p/"setup_server_common_environment.py")],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))','print(json.dumps(dict(pid=child.pid)))'])
    result=json.loads(command(client,[PYTHON,'-c',code]));LOCAL.mkdir(exist_ok=True)
    (LOCAL/'server_setup_launch.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result))

def status(client):
    code='\n'.join(['import json','from pathlib import Path','p=Path('+repr(REMOTE)+')','r={}',
        'for n in ["launch.json","state.json"]:',
        ' r[n]=json.loads((p/n).read_text()) if (p/n).exists() else None',
        'for f in sorted(p.glob("*.log")):',
        ' r[f.name]=f.read_text(errors="replace")[-3500:]',
        'print(json.dumps(r))'])
    value=json.loads(command(client,[PYTHON,'-c',code]));LOCAL.mkdir(exist_ok=True)
    (LOCAL/'server_setup_status.json').write_text(json.dumps(value,indent=2))
    print(json.dumps(value,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('operation',choices=['launch','status']);a=p.parse_args()
    with connect() as client:
        {'launch':launch,'status':status}[a.operation](client)
