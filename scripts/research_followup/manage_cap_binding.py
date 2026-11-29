"""Deploy once, inspect server progress, and retrieve verified small artifacts."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import zipfile
import manage_cctu_order_probe as shared
from cap_binding_data import ROOT, OUT, sha

REMOTE = '/root/consdag_audits/cap-binding-qwen3-4b-intervention-training-20261129-v1'


def deploy(client, sftp):
    assert not (OUT / 'deployment.json').exists(), 'Never redeploy a frozen run'
    manifest = json.loads((OUT / 'panel/manifest.json').read_text())
    for name, digest in manifest['hashes'].items():
        assert sha(OUT / 'panel' / name) == digest
    for name, digest in manifest['source_sha256'].items():
        assert sha(Path(__file__).with_name(name)) == digest
    assert sha(ROOT / 'reports/cap_binding_training_protocol_20261129.md') == manifest['protocol_sha256']
    assert sha(ROOT / 'configs/cap_binding_training_20261129.json') == manifest['config_sha256']
    sftp.mkdir(REMOTE)
    paths = {Path(__file__).with_name(n): 'scripts/research_followup/' + n for n in
             ['cap_binding_runner.py', 'cap_binding_waiter.py', 'cap_binding_data.py']}
    paths.update({OUT / 'panel' / n: 'panel/' + n for n in ['train.jsonl', 'eval.jsonl', 'manifest.json']})
    paths[ROOT / 'configs/cap_binding_training_20261129.json'] = 'config.json'
    with zipfile.ZipFile(OUT / 'registered_sources.zip', 'x', zipfile.ZIP_DEFLATED) as z:
        for n in manifest['source_sha256']:
            z.write(Path(__file__).with_name(n), n)
        for n in ['reports/cap_binding_training_protocol_20261129.md', 'configs/cap_binding_training_20261129.json']:
            z.write(ROOT / n, n)
    with redirect_stdout(io.StringIO()):
        for local, dest in paths.items():
            shared.upload_file(sftp, local, REMOTE + '/' + dest)
    for local, dest in paths.items():
        assert sha(local) == shared.remote_digest(sftp, REMOTE + '/' + dest)
    flight = shared.command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1', 'HF_HUB_OFFLINE=1',
        'TRANSFORMERS_OFFLINE=1', shared.PYTHON, REMOTE + '/scripts/research_followup/cap_binding_runner.py',
        '--root', REMOTE, '--prepare-only'])
    sftp.get(REMOTE + '/preflight.json', str(OUT / 'preflight.json'))
    cfg = json.loads((ROOT / 'configs/cap_binding_training_20261129.json').read_text())
    preflight = json.loads((OUT / 'preflight.json').read_text())
    reference = json.loads((ROOT / 'outputs/cctu_typed_extraction_20261128_v1/run_results/preflight.json').read_text())
    assert preflight['model_sha256'] == reference['model_sha256']
    assert preflight['loader_sha256'] == reference['loader_sha256']
    assert preflight['train_rows'] == manifest['train_rows'] == 432
    code = '\n'.join(['import subprocess,json', 'from pathlib import Path', f'p=Path({REMOTE!r})',
        'log=(p/"run.log").open("x")',
        f'child=subprocess.Popen({[shared.PYTHON, REMOTE + "/scripts/research_followup/cap_binding_waiter.py"]!r},stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))', 'print(json.dumps(dict(pid=child.pid)))'])
    launch = json.loads(shared.command(client, [shared.PYTHON, '-c', code]))
    record = dict(utc=datetime.now(timezone.utc).isoformat(), remote=REMOTE, launch=launch,
        files={dest: sha(local) for local, dest in paths.items()}, evaluation_labels_uploaded=False,
        source_archive_sha256=sha(OUT / 'registered_sources.zip'), active_seconds_cap=cfg['active_seconds_cap'])
    (OUT / 'deployment.json').write_text(json.dumps(record, indent=2), encoding='utf8')
    print(flight)
    print(json.dumps(record, indent=2))


def status(client):
    code = '\n'.join(['import json,subprocess', 'from pathlib import Path', f'p=Path({REMOTE!r})',
        'r={"state":json.loads((p/"state.json").read_text()) if (p/"state.json").exists() else None,"arms":{}}',
        'for a in ["zero","ce","change","consistent"]:',
        ' q=p/"results"/a',
        ' r["arms"][a]={n:sum(1 for _ in (q/n).open()) if (q/n).exists() else 0 for n in ["predictions.jsonl","train_steps.jsonl"]}',
        ' r["arms"][a]["complete"]=(q/"complete.json").exists()',
        'r["log_tail"]=(p/"run.log").read_text()[-1800:] if (p/"run.log").exists() else ""',
        'r["gpu"]=subprocess.run(["nvidia-smi","--query-gpu=timestamp,uuid,utilization.gpu,memory.used","--format=csv,noheader"],capture_output=True,text=True).stdout',
        'print(json.dumps(r))'])
    value = json.loads(shared.command(client, [shared.PYTHON, '-c', code]))
    (OUT / 'status.json').write_text(json.dumps(value, indent=2), encoding='utf8')
    print(json.dumps(value, indent=2))


def fetch(client, sftp):
    code = '\n'.join(['import json', 'from pathlib import Path', f'p=Path({(REMOTE + "/results")!r})',
        'print(json.dumps([str(f.relative_to(p)) for f in p.rglob("*") if f.is_file() and "adapter" not in f.parts and f.suffix in [".json",".jsonl"]]))'])
    paths = json.loads(shared.command(client, [shared.PYTHON, '-c', code]))
    receipt = {}
    for name in paths:
        dest = OUT / 'run_results' / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        sftp.get(REMOTE + '/results/' + name, str(dest))
        expected = shared.remote_digest(sftp, REMOTE + '/results/' + name)
        assert sha(dest) == expected
        receipt[name] = expected
    (OUT / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf8')
    print(json.dumps(dict(verified_files=len(paths), adapter_weights_retained_on_server=True)))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('op', choices=['deploy', 'status', 'fetch'])
    args = p.parse_args()
    with shared.connect() as client, client.open_sftp() as sftp:
        if args.op == 'deploy':
            deploy(client, sftp)
        elif args.op == 'status':
            status(client)
        else:
            fetch(client, sftp)
