"""Seal the existing factorial protocol with the independently fixed 128-step SFT."""
import ast
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL = ROOT / 'outputs/compiler_reward_separation_20261129_early128_v1_server'
TAG = '_early128_v1'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    LOCAL.mkdir(exist_ok=False)
    status = json.loads((ROOT / 'outputs/compiler_early_sft_20261129_v1_local/status.json').read_text())
    training = status['results/sft/metadata.json']
    probe = json.loads((ROOT / 'outputs/compiler_early_sft_20261129_v1_local/retry_status.json').read_text())
    assert probe['probe_retry_state.json']['status'] == 'complete_replay_verified'
    assert probe['results/probe_retry_pathfix/summary.json']['suggest_full_factorial_grpo']
    assert training['status'] == 'complete' and training['optimizer_steps'] == 128
    cfg = json.loads((ROOT / 'configs/compiler_reward_separation_20261129_v4.json').read_text())
    metadata = dict(initialization_kind='fresh_fixed128_sft', training_metadata=training,
                    data_hash_scope='Only train was used for SFT. Evaluation file hashes are recorded for factorial preparation, not SFT selection.',
                    data_sha256={s:sha(ROOT / cfg['data'] / (s + '.jsonl')) for s in ['train'] + cfg['eval_splits']})
    assert metadata['data_sha256']['train'] == training['data_sha256']['train']
    mpath = LOCAL / 'initialization_metadata.json'
    mpath.write_text(json.dumps(metadata, indent=2), encoding='utf8')
    original = dict(cfg)
    cfg.update(experiment='compiler-functional-semantic-reward-separation-qwen3-0.6b-fixed128-sft-20261129',
               adapter=cfg['adapter'].replace('_v4', TAG),
               initialization_kind='fresh_fixed128_sft',
               initialization_selection='Fixed 128 steps before probe; no evaluation-set selection.',
               initial_source_sha256={
                   'initial_adapter/adapter_config.json':training['adapter_sha256']['adapter_config.json'],
                   'initial_adapter/adapter_model.safetensors':training['adapter_sha256']['adapter_model.safetensors'],
                   'initial_metrics.json':sha(mpath)})
    changed = {k for k in set(original) | set(cfg) if original.get(k) != cfg.get(k)}
    assert changed == {'experiment','adapter','initialization_kind','initialization_selection','initial_source_sha256'}
    config_path = ROOT / 'configs/compiler_reward_separation_20261129_early128_v1.json'
    assert not config_path.exists()
    config_path.write_text(json.dumps(cfg, indent=2), encoding='utf8')
    cloned = {}
    for name in ['compiler_reward_runner_v4.py','server_compiler_v4_wrapper.py','audit_compiler_reward_v4.py']:
        old = (Path(__file__).parent / name).read_text(encoding='utf8')
        new = old.replace('_v4', TAG)
        # Exact reverse transformation proves unchanged scientific implementation.
        assert new.replace(TAG, '_v4') == old
        ast.parse(new)
        path = Path(__file__).parent / name.replace('_v4', TAG)
        assert not path.exists()
        path.write_text(new, encoding='utf8')
        cloned[path.name] = dict(reference=name, change='module/config/output/protocol names only', sha256=sha(path))
    manager = (Path(__file__).parent / 'manage_server_compiler_v4.py').read_text(encoding='utf8').replace('_v4', TAG)
    manager = manager.replace("/root/autodl-tmp/consdag-compiler-reward-separation-20261129-v4", "/root/autodl-tmp/consdag-compiler-reward-separation-early128-20261129-v1")
    manager = manager.replace('LOCAL.mkdir(exist_ok=False)', "assert LOCAL.is_dir() and not (LOCAL/'deployment.zip').exists()")
    manager = manager.replace("    paths=list((ROOT/'src').glob('*.py'))", "    assert json.loads((LOCAL/'preflight.json').read_text())['status']=='PASS'\n    paths=list((ROOT/'src').glob('*.py'))")
    upload = "        upload_file(sftp,LOCAL/'deployment_registration.json',REMOTE+'/deployment_registration.json')"
    assert manager.count(upload) == 1
    manager = manager.replace(upload, upload + "\n        upload_file(sftp,LOCAL/'initialization_metadata.json',REMOTE+'/initialization_metadata.json')")
    manager = manager.replace('/root/ConsDagV6Frozen/outputs/e1/Qwen3-0.6B-v5-seed42',
                              '/root/autodl-tmp/consdag-compiler-early-sft128-20261129-v1/results/sft')
    old_line = "        'shutil.copyfile(source/\"metrics.json\",out/\"initial_metrics.json\")',"
    new_lines = "\n".join([
        "        'meta=json.loads((p/\"initialization_metadata.json\").read_text())',",
        "        'assert json.loads((source/\"metadata.json\").read_text())==meta[\"training_metadata\"]',",
        "        'probe=source.parent/\"probe_retry_pathfix\"',",
        "        'assert json.loads((probe/\"completion.json\").read_text())[\"status\"]==\"complete_replay_verified\"',",
        "        'assert json.loads((probe/\"summary.json\").read_text())[\"suggest_full_factorial_grpo\"]',",
        "        'shutil.copyfile(p/\"initialization_metadata.json\",out/\"initial_metrics.json\")',"])
    assert manager.count(old_line) == 1
    manager = manager.replace(old_line, new_lines)
    ast.parse(manager)
    path = Path(__file__).parent / 'manage_server_compiler_early128_v1.py'
    assert not path.exists()
    path.write_text(manager, encoding='utf8')
    result = dict(status='PASS', changed_config_keys=sorted(changed), exact_scientific_source_reuse=cloned,
                  probe_completion=probe['results/probe_retry_pathfix/completion.json'],
                  probe_summary=probe['results/probe_retry_pathfix/summary.json'],
                  unchanged_reward_training_sampler=True, fixed_sft_steps=128)
    (LOCAL/'preflight.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps(dict(status='PASS', changed_config_keys=sorted(changed), source_files=len(cloned))))


if __name__ == '__main__':
    main()
