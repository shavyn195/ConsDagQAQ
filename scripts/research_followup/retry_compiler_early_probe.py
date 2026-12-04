"""Resume the frozen signal probe after its pre-inference archive-path failure."""
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import sha
from run_v6_relay import GpuLock, gpu_state, idle, require_device


def utc():
    return datetime.now(timezone.utc).isoformat()


def state(**values):
    p = ROOT / 'probe_retry_state.tmp'
    p.write_text(json.dumps(dict(utc=utc(), pid=os.getpid(), **values), indent=2))
    p.replace(ROOT / 'probe_retry_state.json')


def preflight():
    reg = json.loads((ROOT / 'deployment_registration.json').read_text())
    for name, digest in reg['sha256'].items():
        assert sha(ROOT / name) == digest, name
    old = json.loads((ROOT / 'pipeline_state.json').read_text())
    assert old['status'] == 'failed' and "('probe', 1)" in old['error']
    assert not (ROOT / 'results/probe/rollouts.jsonl').exists()
    assert not (ROOT / 'results/probe/groups.jsonl').exists()
    metadata = json.loads((ROOT / 'results/sft/metadata.json').read_text())
    assert metadata['status'] == 'complete' and metadata['optimizer_steps'] == 128
    for name, digest in metadata['adapter_sha256'].items():
        assert sha(ROOT / 'results/sft/adapter' / name) == digest, name
    cfg = json.loads((ROOT / 'configs/compiler_early_sft_20261129_v1.json').read_text())
    probe = json.loads((ROOT / 'results/probe_config.json').read_text())
    template = json.loads((ROOT / 'configs/compiler_early_probe_template_20261129_v1.json').read_text())
    template.update(metadata_sha256=sha(ROOT / 'results/sft/metadata.json'),
                    adapter_model_sha256=sha(ROOT / 'results/sft/adapter/adapter_model.safetensors'),
                    adapter_config_sha256=sha(ROOT / 'results/sft/adapter/adapter_config.json'))
    assert probe == template
    assert sha(ROOT / cfg['data']) == cfg['train_sha256']
    assert sha(ROOT / cfg['model'] / 'model.safetensors') == cfg['model_sha256']
    assert sha(ROOT / cfg['model'] / 'tokenizer.json') == cfg['tokenizer_sha256']
    assert sha(ROOT / 'reference_panel/train.jsonl') == cfg['panel_sha256']
    # Reproduce the failing archive operation on the corrected absolute paths.
    paths = [ROOT / 'results/probe_config.json', ROOT / 'configs/common_runtime_20261129.json']
    with zipfile.ZipFile(io.BytesIO(), 'w') as archive:
        for path in paths:
            assert path.is_file()
            archive.write(path, path.relative_to(ROOT))
    from require_common_runtime import verify_runtime
    verify_runtime(ROOT / 'configs/common_runtime_20261129.json')
    return cfg


def main():
    cfg = preflight()
    if '--preflight-only' in sys.argv:
        print(json.dumps(dict(status='PASS', sft_steps=128, frozen_inputs_unchanged=True,
                              absolute_archive_paths_verified=True)))
        return
    assert not (ROOT / 'probe_retry_state.json').exists()
    assert not (ROOT / 'results/probe_retry_pathfix').exists()
    receipt = dict(utc=utc(), reason='Relative runtime-lock path failed before model loading or sampling.',
                   correction='Pass absolute paths to the unchanged frozen probe; reuse completed SFT.',
                   preserved_failure='results/probe', output='results/probe_retry_pathfix',
                   runner_sha256=sha(Path(__file__)), config_sha256=sha(ROOT / 'results/probe_config.json'))
    (ROOT / 'probe_retry_amendment.json').write_text(json.dumps(receipt, indent=2))
    state(status='waiting_for_gpu')
    deadline = time.monotonic() + cfg['wait_seconds_cap']
    while time.monotonic() < deadline:
        gpu = gpu_state('0'); require_device(gpu)
        assert gpu['uuid'] == cfg['gpu_uuid']
        if not idle(gpu):
            time.sleep(15); continue
        try:
            lock = GpuLock(gpu['uuid']); lock.__enter__()
        except ValueError:
            time.sleep(15); continue
        try:
            if not idle(gpu_state('0')):
                continue
            receipt.update(acquired_utc=utc(), gpu=gpu, lock_path=str(lock.path))
            (ROOT / 'probe_retry_lock.json').write_text(json.dumps(receipt, indent=2))
            env = dict(os.environ, CONSDAG_PARITY_LOCK_HELD='1', CONSDAG_V6_LOCK_FD=str(lock.fd),
                       CONSDAG_V6_GPU_UUID=gpu['uuid'], CUDA_VISIBLE_DEVICES=gpu['uuid'],
                       OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
            args = dict(model=cfg['model'], adapter='results/sft/adapter', metadata='results/sft/metadata.json',
                        train_data=cfg['data'], panel='reference_panel/train.jsonl',
                        runtime_lock='configs/common_runtime_20261129.json', config='results/probe_config.json',
                        output='results/probe_retry_pathfix')
            command = [sys.executable, '-u', str(ROOT / 'scripts/research_followup/compiler_early_signal_probe.py')]
            for key, value in args.items():
                command += ['--' + key.replace('_', '-'), str(ROOT / value)]
            state(status='running', stage='probe', sft_reused=True)
            with (ROOT / 'probe_retry.log').open('x') as log:
                result = subprocess.run(command, cwd=ROOT, env=env, pass_fds=(lock.fd,), stdout=log,
                                        stderr=subprocess.STDOUT, timeout=cfg['probe_seconds_cap'])
            assert result.returncode == 0, result.returncode
            out = ROOT / args['output']
            done = json.loads((out / 'completion.json').read_text())
            assert done['status'] == 'complete_replay_verified'
            preflight()
            state(status='complete_replay_verified', sft_reused=True,
                  summary=json.loads((out / 'summary.json').read_text()))
            return
        finally:
            lock.__exit__(None, None, None)
            receipt['released_utc'] = utc()
            (ROOT / 'probe_retry_lock.json').write_text(json.dumps(receipt, indent=2))
    state(status='expired_without_launch')


if __name__ == '__main__':
    try:
        main()
    except BaseException as error:
        if '--preflight-only' not in sys.argv:
            state(status='failed', error=repr(error))
        raise
