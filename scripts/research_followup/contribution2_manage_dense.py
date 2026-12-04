"""Deploy a fresh, bounded resource-credit pilot; preserve prior artifacts."""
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
from contribution2_manage_memory_grpo import paths as previous_paths

REMOTE = '/root/consdag_audits/contract-sft-dense-resource-feedback-GRPO-20261127-v1'
LOCAL = ROOT/'outputs/contribution2_dense_feedback_20261127_v1'
CONFIG = 'configs/contribution2_dense_feedback_20261127.json'


def paths():
    extra = [CONFIG, 'tests/test_contribution2_coupled_credit.py',
             'tests/smoke_resource_credit_torch.py', 'tests/test_contribution2_dense_feedback.py', 'tests/smoke_dense_feedback_torch.py', 'tests/test_contribution2_component_advantage.py'] + ['scripts/research_followup/'+n for n in (
                'contribution2_manage_dense.py', 'contribution2_dense_grpo.py',
                'contribution2_train_dense.py', 'contribution2_component_advantage.py',
                'contribution2_coupled_credit.py', 'contribution2_dense_feedback.py', 'contribution2_wait_dense.py')]
    return sorted(set(previous_paths()+extra))


def deploy(client, sftp):
    command(client, [PYTHON, '-c', 'from pathlib import Path; assert not Path('+repr(REMOTE)+').exists(), "Preserve prior run"'])
    sftp.mkdir(REMOTE)
    for name in paths():
        with redirect_stdout(io.StringIO()):
            upload_file(sftp, ROOT/name, REMOTE+'/'+name)
    env = ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1',
        'PYTHONPATH=/root/ConsDagV6Frozen/src:/root/ConsDagSubmissionReview/src', PYTHON]
    code = 'import runpy;m=runpy.run_path('+repr(REMOTE+'/tests/test_contribution2_coupled_credit.py')+');fs=[f for n,f in m.items() if n.startswith("test_")];[f() for f in fs];print("PASS",len(fs))'
    tests = command(client, env+['-c', code])
    component_code = code.replace('test_contribution2_coupled_credit.py', 'test_contribution2_component_advantage.py')
    component_tests = command(client, env+['-c', component_code])
    dense_tests = command(client, env+['-c', code.replace('test_contribution2_coupled_credit.py', 'test_contribution2_dense_feedback.py')])
    dense_torch = command(client, env+[REMOTE+'/tests/smoke_dense_feedback_torch.py'])
    torch_smoke = command(client, env+[REMOTE+'/tests/smoke_resource_credit_torch.py'])
    preflight = command(client, env+[REMOTE+'/scripts/research_followup/contribution2_dense_grpo.py',
        '--root', '/root/ConsDagV6Frozen', '--config', REMOTE+'/'+CONFIG,
        '--out', REMOTE+'/preflight', '--prepare-only'])
    args = [PYTHON, REMOTE+'/scripts/research_followup/contribution2_wait_dense.py',
            '--root', '/root/ConsDagV6Frozen', '--config', REMOTE+'/'+CONFIG,
            '--out', REMOTE+'/results']
    code = '\n'.join(['import subprocess,json', 'from pathlib import Path',
        'p=Path('+repr(REMOTE)+')', 'log=(p/"run.log").open("x")',
        'child=subprocess.Popen('+repr(args)+',stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid,args='+repr(args)+')))',
        'print(json.dumps(dict(pid=child.pid)))'])
    launch = json.loads(command(client, [PYTHON, '-c', code]))
    LOCAL.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(LOCAL/'run_source_bytes.zip', 'x', zipfile.ZIP_DEFLATED) as archive:
        for name in paths(): archive.write(ROOT/name, name)
    receipt = dict(utc=datetime.now(timezone.utc).isoformat(), remote=REMOTE,
        tests=tests, component_tests=component_tests, dense_tests=dense_tests, dense_torch=dense_torch, torch_smoke=torch_smoke, preflight=preflight, launch=launch,
        source_sha256={name: digest(ROOT/name) for name in paths()},
        estimated_active_seconds=3300, active_seconds_cap=7200)
    (LOCAL/'deployment.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps(receipt), flush=True)


def status(client, sftp):
    code = '\n'.join(['import json,subprocess', 'from pathlib import Path',
        'p=Path('+repr(REMOTE)+')',
        'r={n:json.loads((p/n).read_text()) if (p/n).exists() else None for n in ["launch.json","results/waiter_state.json","results/completion.json"]}',
        'r["counts"]={n:sum(1 for _ in (p/"results"/n).open()) if (p/"results"/n).exists() else 0 for n in ["calls.jsonl","sequence/train_steps.jsonl","counterfactual/train_steps.jsonl","shifted/train_steps.jsonl"]}',
        'r["log_tail"]=(p/"run.log").read_text()[-2200:] if (p/"run.log").exists() else ""',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,utilization.gpu,memory.used","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    result = dict(utc=datetime.now(timezone.utc).isoformat(),
                  **json.loads(command(client, [PYTHON, '-c', code])))
    LOCAL.mkdir(parents=True, exist_ok=True)
    (LOCAL/'status.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result), flush=True)


def fetch(client, sftp):
    LOCAL.mkdir(parents=True, exist_ok=True)
    with redirect_stdout(io.StringIO()):
        download_tree(sftp, REMOTE+'/results', LOCAL/'results')
    receipt = {}
    for f in (LOCAL/'results').rglob('*'):
        if f.is_file():
            name = f.relative_to(LOCAL/'results').as_posix()
            expected = remote_digest(sftp, REMOTE+'/results/'+name)
            assert digest(f) == expected, name
            receipt[name] = expected
    (LOCAL/'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
    print(json.dumps(dict(files_verified=len(receipt))), flush=True)


if __name__ == '__main__':
    with connect() as client, client.open_sftp() as sftp:
        print('Ready: deploy, status, fetch, quit', flush=True)
        while True:
            action = input().strip()
            if action == 'quit': break
            try: {'deploy': deploy, 'status': status, 'fetch': fetch}[action](client, sftp)
            except Exception as exc:
                print(json.dumps(dict(error=type(exc).__name__, message=str(exc))), flush=True)
