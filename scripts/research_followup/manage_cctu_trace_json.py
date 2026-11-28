"""One-shot deploy/status/fetch for the frozen execution consequence diagnosis."""
import argparse
from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import zipfile
import manage_cctu_order_probe as shared
from audit_cctu_trace_json import verify_inputs as verify_frozen

shared.REMOTE = '/root/consdag_audits/cctu-trace-json-coverage-qwen3-4b-20261128-v1'
shared.LOCAL = shared.ROOT / 'outputs/cctu_trace_json_control_20261128_v1'


def deploy(client, sftp):
    root, local, remote = shared.ROOT, shared.LOCAL, shared.REMOTE
    assert not (local / 'deployment.json').exists(), 'One-shot deployment; preserve existing run'
    m, _, _ = verify_frozen()
    registration = local / 'auditor_registration.json'
    assert not registration.exists(), 'Preserve previous registration'
    with zipfile.ZipFile(local / 'auditor_sources.zip', 'x', zipfile.ZIP_DEFLATED) as z:
        for name in m['source_sha256']:
            z.write(root / name, name)
        z.write(root / 'reports/cctu_trace_json_control_protocol_20261128.md', 'protocol.md')
    registration.write_text(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),
        manifest_sha256=shared.digest(local / 'frozen_panel/manifest.json'),
        sources_zip_sha256=shared.digest(local / 'auditor_sources.zip'),
        source_sha256=m['source_sha256']), indent=2), encoding='utf8')
    sftp.mkdir(remote)
    paths = {n: n for n in ['scripts/research_followup/cctu_order_probe.py',
                           'scripts/research_followup/cctu_trace_json_runner.py', 'scripts/research_followup/cctu_trace_json_grammar.py', 'scripts/research_followup/cctu_trace_json_waiter.py',
                           'reports/cctu_trace_json_control_protocol_20261128.md']}
    for name in ['panel.jsonl', 'manifest.json']:
        paths[(local / 'frozen_panel' / name).relative_to(root).as_posix()] = 'panel/' + name
    with redirect_stdout(io.StringIO()):
        for source, target in paths.items():
            shared.upload_file(sftp, root / source, remote + '/' + target)
    for source, target in paths.items():
        assert shared.remote_digest(sftp, remote + '/' + target) == shared.digest(root / source)
    preflight = shared.command(client, ['env', 'CUDA_VISIBLE_DEVICES=', 'OMP_NUM_THREADS=1', 'HF_HUB_OFFLINE=1',
        'TRANSFORMERS_OFFLINE=1', shared.PYTHON, remote + '/scripts/research_followup/cctu_trace_json_runner.py',
        'run', '--panel', remote + '/panel', '--out', remote + '/preflight', '--prepare-only'])
    # Verify exact remote model/loader/decoding before scheduling, not only after.
    remote_preflight = json.loads(shared.command(client, [shared.PYTHON, '-c',
        f'from pathlib import Path;print(Path({(remote + "/preflight/preflight.json")!r}).read_text())']))
    reference = json.loads((root / 'outputs/cctu_typed_extraction_20261128_v1/run_results/preflight.json').read_text())
    for field in ['model_sha256', 'loader_sha256', 'decoding', 'active_seconds_cap']:
        assert remote_preflight[field] == reference[field], field
    with zipfile.ZipFile(local / 'deployed_sources.zip', 'x', zipfile.ZIP_DEFLATED) as z:
        for name in paths:
            z.write(root / name, name)
        z.write(Path(__file__), 'scripts/research_followup/manage_cctu_trace_json.py')
    code = '\n'.join(['import subprocess,json', 'from pathlib import Path', f'p=Path({remote!r})',
        'log=(p/"run.log").open("x")',
        f'child=subprocess.Popen({[shared.PYTHON,remote + "/scripts/research_followup/cctu_trace_json_waiter.py"]!r},stdout=log,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,start_new_session=True)',
        '(p/"launch.json").write_text(json.dumps(dict(pid=child.pid)))', 'print(json.dumps(dict(pid=child.pid)))'])
    launch = json.loads(shared.command(client, [shared.PYTHON, '-c', code]))
    record = dict(utc=datetime.now(timezone.utc).isoformat(), remote=remote, launch=launch, preflight=preflight,
                  files={name: shared.digest(root / name) for name in paths}, probe_labels_uploaded=False,
                  gold_constraints_uploaded_only_in_oracle_arm=True)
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
