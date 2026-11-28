"""One-shot server deployment with source and retrieval checksums."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
import zipfile
import manage_cctu_order_probe as shared
from prepare_cctu_witness_review import verify_frozen

shared.REMOTE = '/root/consdag_audits/cctu-cap-witness-review-qwen3-4b-20261128-v1'
shared.LOCAL = shared.ROOT / 'outputs/cctu_witness_review_20261128_v1'


def deploy(client, sftp):
    root, local, remote = shared.ROOT, shared.LOCAL, shared.REMOTE
    assert not (local / 'deployment.json').exists(), 'Do not redeploy a frozen run'
    manifest, cases, tasks = verify_frozen()
    with zipfile.ZipFile(local / 'auditor_sources.zip', 'x', zipfile.ZIP_DEFLATED) as z:
        for name in manifest['source_sha256']:
            z.write(root / name, name)
        z.write(root / 'reports/cctu_witness_review_protocol_20261128.md', 'reports/cctu_witness_review_protocol_20261128.md')
    (local / 'auditor_registration.json').write_text(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),
        manifest_sha256=shared.digest(local / 'frozen_panel/manifest.json'),
        sources_zip_sha256=shared.digest(local / 'auditor_sources.zip')), indent=2), encoding='utf8')
    sftp.mkdir(remote)
    paths = {'scripts/research_followup/' + n: 'scripts/research_followup/' + n for n in ['cctu_witness_runner.py', 'cctu_witness_waiter.py']}
    for name in ['panel.jsonl', 'manifest.json']:
        paths[(local / 'frozen_panel' / name).relative_to(root).as_posix()] = 'panel/' + name
    with redirect_stdout(io.StringIO()):
        for source, target in paths.items():
            shared.upload_file(sftp, root / source, remote + '/' + target)
    for source, target in paths.items():
        assert shared.remote_digest(sftp, remote + '/' + target) == shared.digest(root / source)
    flight_text = shared.command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1', 'HF_HUB_OFFLINE=1',
        'TRANSFORMERS_OFFLINE=1', shared.PYTHON, remote + '/scripts/research_followup/cctu_witness_runner.py',
        'run', '--panel', remote + '/panel', '--out', remote + '/preflight', '--prepare-only'])
    flight = json.loads(shared.command(client, [shared.PYTHON, '-c',
        f'from pathlib import Path;print(Path({(remote + "/preflight/preflight.json")!r}).read_text())']))
    reference = json.loads((root / 'outputs/cctu_typed_extraction_20261128_v1/run_results/preflight.json').read_text())
    for field in ['model_sha256', 'loader_sha256', 'decoding']:
        assert flight[field] == reference[field], field
    assert flight['calls'] == len(tasks) and flight['active_seconds_cap'] == 3600
    with zipfile.ZipFile(local / 'deployed_sources.zip', 'x', zipfile.ZIP_DEFLATED) as z:
        for name in paths:
            z.write(root / name, name)
    code = '\n'.join(['import subprocess,json', 'from pathlib import Path', f'p=Path({remote!r})',
        'log=(p/"run.log").open("x")',
        f'child=subprocess.Popen({[shared.PYTHON, remote + "/scripts/research_followup/cctu_witness_waiter.py"]!r},stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))', 'print(json.dumps(dict(pid=child.pid)))'])
    launch = json.loads(shared.command(client, [shared.PYTHON, '-c', code]))
    record = dict(utc=datetime.now(timezone.utc).isoformat(), remote=remote, launch=launch, preflight=flight_text,
                  files={name: shared.digest(root / name) for name in paths}, labels_uploaded=False, gold_probes_uploaded=False)
    (local / 'deployment.json').write_text(json.dumps(record, indent=2), encoding='utf8')
    print(json.dumps(record, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('op', choices=['deploy', 'status', 'fetch'])
    a = p.parse_args()
    with shared.connect() as client, client.open_sftp() as sftp:
        if a.op == 'deploy':
            deploy(client, sftp)
        elif a.op == 'fetch':
            shared.fetch(client, sftp)
        else:
            shared.status(client)
