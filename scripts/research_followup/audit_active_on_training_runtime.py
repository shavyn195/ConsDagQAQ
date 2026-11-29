"""Run the unmodified frozen auditor on the server's Python, CPU only."""
from datetime import datetime,timezone
import json
from pathlib import Path
from manage_active_reward import LOCAL,REMOTE
from manage_structure_supplement import connect,command,PYTHON
from remote_gpu import digest

REPLAY='/root/consdag_audits/active-reward-replay-20261129-v1'

if __name__=='__main__':
    with connect() as client,client.open_sftp() as sftp:
        command(client,[PYTHON,'-c','from pathlib import Path;Path('+repr(REPLAY)+').mkdir(exist_ok=True)'])
        for name in ['run_source_bytes.zip','deployment.json','receipt.json']:
            sftp.put(str(LOCAL/name),REPLAY+'/'+name)
        baseline=LOCAL.parent/'reward_separation_20261129_v1'
        sftp.put(str(baseline/'audit.json'),REPLAY+'/baseline_audit.json')
        code='\n'.join([
            'import zipfile,json,hashlib,subprocess,os,sys', 'from pathlib import Path',
            'root=Path('+repr(REPLAY)+')',
            'with zipfile.ZipFile(root/"run_source_bytes.zip") as z:',
            ' for name in z.namelist():',
            '  p=(root/name).resolve();assert root in p.parents',
            '  p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(z.read(name))',
            'out=root/"outputs/active_reward_20261129_v1";out.mkdir(parents=True,exist_ok=True)',
            'for name in ["run_source_bytes.zip","deployment.json","receipt.json"]:',
            ' if not (out/name).exists(): (out/name).symlink_to(root/name)',
            'if not (out/"results").exists(): (out/"results").symlink_to('+repr(REMOTE+'/results')+')',
            'base=root/"outputs/reward_separation_20261129_v1";base.mkdir(parents=True,exist_ok=True)',
            'if not (base/"audit.json").exists(): (base/"audit.json").symlink_to(root/"baseline_audit.json")',
            'if not (base/"results").exists(): (base/"results").symlink_to("/root/consdag_audits/pure-function-constraint-reward-GRPO-20261129-v1/results")',
            'data=root/"data";data.mkdir(exist_ok=True)',
            'if not (data/"processed_v6").exists(): (data/"processed_v6").symlink_to("/root/ConsDagV6Frozen/data/processed_v6")',
            'env=dict(os.environ,CUDA_VISIBLE_DEVICES="",OMP_NUM_THREADS="1",PYTHONPATH="/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src")',
            'p=subprocess.run([sys.executable,str(root/"scripts/research_followup/audit_active_reward.py")],env=env,text=True,capture_output=True)',
            '(root/"audit.stdout.log").write_text(p.stdout);(root/"audit.stderr.log").write_text(p.stderr)',
            'print(json.dumps(dict(returncode=p.returncode,python=sys.version,stdout=p.stdout,stderr=p.stderr[-3000:])))'
        ])
        result=json.loads(command(client,[PYTHON,'-c',code]))
        result.update(utc=datetime.now(timezone.utc).isoformat(),replay_root=REPLAY,
            reason='Use training Python 3.12 runtime for exact normalization replay; CPU only')
        (LOCAL/'runtime_audit_receipt.json').write_text(json.dumps(result,indent=2))
        assert result['returncode']==0,result['stderr']
        sftp.get(REPLAY+'/outputs/active_reward_20261129_v1/audit.json',str(LOCAL/'audit.json'))
        remote_sha=command(client,[PYTHON,'-c','import hashlib;from pathlib import Path;print(hashlib.sha256(Path('+repr(REPLAY+'/outputs/active_reward_20261129_v1/audit.json')+').read_bytes()).hexdigest())']).strip()
        assert digest(LOCAL/'audit.json')==remote_sha
        result['audit_sha256']=remote_sha
        (LOCAL/'runtime_audit_receipt.json').write_text(json.dumps(result,indent=2))
        print(result['stdout'])
