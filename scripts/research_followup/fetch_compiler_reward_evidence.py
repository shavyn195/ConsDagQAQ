"""Fetch immutable completed factorial/control records with SHA verification."""
import hashlib
import json
from pathlib import Path
from manage_structure_supplement import connect,command,ROOT
from manage_server_compiler_early128_v1 import REMOTE,NEW_PY

LOCAL=ROOT/'outputs/compiler_reward_evidence_20261129_v1'
RUNS={'factorial':'outputs/compiler_reward_separation_20261129_early128_v1',
      'semantic':'outputs/compiler_semantic_only_fixed128_20261129_v1'}


def main():
    code='''
import hashlib,json
from pathlib import Path
root=Path(REMOTE);result={}
for label,path in RUNS.items():
 p=root/path
 assert json.loads((p/'audit.json').read_text())['status']=='complete_replay_verified'
 paths=list(p.glob('*.json'))+list(p.glob('*.zip'))+list((p/'panel').glob('*.jsonl'))
 paths+=list((p/'results').glob('*.json'))+list((p/'results').glob('*.jsonl'))
 for arm in (p/'results').iterdir():
  if arm.is_dir():paths+=list(arm.glob('*.json'))+list(arm.glob('*.jsonl'))
 result[label]={str(q.relative_to(p)):dict(sha256=hashlib.sha256(q.read_bytes()).hexdigest(),bytes=q.stat().st_size) for q in paths}
print(json.dumps(result))
'''
    LOCAL.mkdir(exist_ok=True)
    with connect() as client:
        manifest=json.loads(command(client,[NEW_PY,'-c','REMOTE='+repr(REMOTE)+'\nRUNS='+repr(RUNS)+'\n'+code]))
        with client.open_sftp() as sftp:
            for label,files in manifest.items():
                for name,info in files.items():
                    path=LOCAL/label/name
                    assert path.resolve().is_relative_to(LOCAL.resolve())
                    path.parent.mkdir(parents=True,exist_ok=True)
                    if not path.exists():sftp.get(REMOTE+'/'+RUNS[label]+'/'+name,str(path))
                    assert hashlib.sha256(path.read_bytes()).hexdigest()==info['sha256'],str(path)
    (LOCAL/'manifest.json').write_text(json.dumps(manifest,indent=2))
    print(json.dumps(dict(status='PASS',files=sum(map(len,manifest.values())),
                         bytes=sum(i['bytes'] for v in manifest.values() for i in v.values()))))


if __name__=='__main__':main()
