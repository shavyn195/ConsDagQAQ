"""Deploy, monitor, and fetch the frozen-model memory probe."""
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).parent))
from manage_structure_supplement import command, connect, PYTHON, ROOT
from remote_gpu import upload_file, download_tree, digest, remote_digest

REMOTE = '/root/consdag_audits/memory-consumption-controls-20261126-v1'
LOCAL = ROOT / 'outputs/memory_consumption_controls_20261126'
CONFIG = 'configs/memory_consumption_control_20261126.json'
ADAPTER = '/root/consdag_audits/shared-planner-learning-20261126-v2/results/adapter'


def _paths():
    return [CONFIG, 'tests/test_memory_consumption_control.py',
            'scripts/research_followup/memory_consumption_control.py',
            'scripts/research_followup/common.py',
            'scripts/research_followup/memory_workflow_probe.py',
            'scripts/research_followup/format_recovery.py',
            'scripts/research_followup/fixed_planner.py',
            'scripts/research_followup/structure_supplement.py',
            'scripts/research_followup/manage_memory_consumption_control.py']


def deploy(client, sftp):
    guard = (
        'from pathlib import Path; p=Path(' + repr(REMOTE) + '); '
        'assert not p.exists(), "remote run directory already exists; preserve it"; '
        'print("clean target")'
    )
    command(client, [PYTHON, '-c', guard])
    sftp.mkdir(REMOTE)
    for name in _paths():
        with redirect_stdout(io.StringIO()):
            upload_file(sftp, ROOT / name, REMOTE + '/' + name)
    env = ['env', 'CUDA_VISIBLE_DEVICES=0', 'OMP_NUM_THREADS=1',
           'PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src', PYTHON]
    test_code = (
        'import runpy; m=runpy.run_path(' + repr(REMOTE + '/tests/test_memory_consumption_control.py') + '); '
        'fs=[f for n,f in m.items() if n.startswith("test_")]; [f() for f in fs]; print("PASS",len(fs))'
    )
    tests = command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1',
                             'CONSDAG_TEST_ROOT=/root/ConsDagV6Frozen',
                             'PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src',
                             PYTHON, '-c', test_code])
    check = command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1', PYTHON, '-c',
        'from pathlib import Path; '
        'assert Path("/root/ConsDagV6Frozen/models/Qwen3-4B").is_dir(); '
        'assert Path(' + repr(ADAPTER) + ').is_dir(); '
        'print("model and adapter present")'])
    worker = [PYTHON, REMOTE + '/scripts/research_followup/memory_consumption_control.py',
              '--root', '/root/ConsDagV6Frozen', '--config', REMOTE+'/'+CONFIG]
    preflight = command(client, ['env','CUDA_VISIBLE_DEVICES=','OMP_NUM_THREADS=1',
        'PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src']+
        worker+['--out',REMOTE+'/preflight','--prepare-only'])
    args = ['timeout','--signal=TERM','--kill-after=15','1900']+worker+['--out',REMOTE+'/results']
    launch_code = '\n'.join([
        'import subprocess,json', 'from pathlib import Path',
        'p=Path(' + repr(REMOTE) + ')',
        'log=(p/"run.log").open("x")',
        'child=subprocess.Popen(' + repr(args) + ',stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid,args=' + repr(args) + ')))',
        'print(json.dumps(dict(waiter_pid=child.pid)))'])
    launch = json.loads(command(client, ['env', 'CUDA_VISIBLE_DEVICES=0', 'OMP_NUM_THREADS=1',
                                         'PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src',
                                         PYTHON, '-c', launch_code]))
    LOCAL.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(LOCAL / 'run_source_bytes.zip', 'w', zipfile.ZIP_DEFLATED) as z:
        for name in _paths():
            z.write(ROOT / name, name)
    record = dict(utc=datetime.now(timezone.utc).isoformat(), remote=REMOTE,
                  tests=tests, dependency_check=check, preflight=preflight, launch=launch,
                  source_sha256={name: digest(ROOT / name) for name in _paths()},
                  adapter=ADAPTER, groups=16, expected_calls=128)
    (LOCAL / 'deployment.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
    print(json.dumps(record), flush=True)


def status(client, sftp):
    code = '\n'.join([
        'import json,subprocess', 'from pathlib import Path',
        'p=Path(' + repr(REMOTE) + ')',
        'r={n:json.loads((p/n).read_text()) if (p/n).exists() else None for n in ["launch.json","results/results.json","results/completion.json","results/failure.json"]}',
        'for n in ["calls.jsonl"]:',
        ' f=p/"results"/n; r[n]=sum(1 for _ in f.open()) if f.exists() else 0',
        'r["log_tail"]=(p/"run.log").read_text()[-1800:] if (p/"run.log").exists() else ""',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    record = dict(utc=datetime.now(timezone.utc).isoformat(), **json.loads(command(client, [PYTHON, '-c', code])))
    LOCAL.mkdir(parents=True, exist_ok=True)
    (LOCAL / 'status.json').write_text(json.dumps(record, indent=2), encoding='utf-8')
    print(json.dumps(record), flush=True)


def fetch(client, sftp):
    LOCAL.mkdir(parents=True, exist_ok=True)
    dest = LOCAL / 'results'
    download_tree(sftp, REMOTE + '/results', dest)
    hashes = {}
    for path in sorted(dest.rglob('*')):
        if path.is_file():
            relative = path.relative_to(dest).as_posix()
            expected = remote_digest(sftp, REMOTE + '/results/' + relative)
            actual = digest(path)
            if actual != expected:
                raise ValueError('SHA mismatch: ' + relative)
            hashes[relative] = expected
    (LOCAL / 'receipt.json').write_text(json.dumps(hashes, indent=2), encoding='utf-8')
    print(json.dumps(dict(files_verified=len(hashes))), flush=True)


if __name__ == '__main__':
    with connect() as client, client.open_sftp() as sftp:
        print('Ready: deploy, status, fetch, quit', flush=True)
        while True:
            op = input().strip()
            if op == 'quit':
                break
            try:
                {'deploy': deploy, 'status': status, 'fetch': fetch}[op](client, sftp)
            except Exception as exc:
                print(json.dumps(dict(error=type(exc).__name__, message=str(exc))), flush=True)
