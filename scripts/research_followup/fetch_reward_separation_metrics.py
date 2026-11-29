"""Fetch completed frozen pilot logs and scores without downloading model weights."""
import json
from datetime import datetime, timezone
from pathlib import Path

from manage_reward_separation import REMOTE, LOCAL
from manage_structure_supplement import connect, command, PYTHON
from remote_gpu import digest


def main():
    client = connect()
    try:
        code = '\n'.join([
            'import json,hashlib', 'from pathlib import Path',
            'p=Path('+repr(REMOTE+'/results')+')',
            'assert json.loads((p/"completion.json").read_text())["status"]=="complete"',
            'r={}', 'for f in p.rglob("*"):',
            ' if f.is_file() and "adapter" not in f.relative_to(p).parts and f.suffix in (".json",".jsonl"):',
            '  r[f.relative_to(p).as_posix()]={"sha256":hashlib.sha256(f.read_bytes()).hexdigest(),"bytes":f.stat().st_size}',
            'print(json.dumps(r))'])
        manifest = json.loads(command(client, [PYTHON, '-c', code]))
        receipt = {}
        with client.open_sftp() as sftp:
            for name, info in sorted(manifest.items()):
                path = LOCAL/'results'/name
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists() or digest(path) != info['sha256']:
                    temp = path.with_name(path.name+'.download')
                    sftp.get(REMOTE+'/results/'+name, str(temp))
                    assert temp.stat().st_size == info['bytes'] and digest(temp) == info['sha256'], name
                    temp.replace(path)
                receipt[name] = digest(path)
        (LOCAL/'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf8')
        (LOCAL/'metrics_fetch.json').write_text(json.dumps(dict(
            utc=datetime.now(timezone.utc).isoformat(), remote=REMOTE,
            selection='All completed result .json/.jsonl outside adapter directories',
            files=manifest), indent=2), encoding='utf8')
        print(json.dumps(dict(files_verified=len(receipt), bytes=sum(x['bytes'] for x in manifest.values()))))
    finally:
        client.close()


if __name__ == '__main__':
    main()
