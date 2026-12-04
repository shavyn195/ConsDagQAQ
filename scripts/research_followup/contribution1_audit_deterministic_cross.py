"""Replay the deterministic factorial study, including its fresh-process gate."""
import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from contribution1_audit_fair_controls import load_json, totals, write_json
from contribution1_audit_seed_replication import audit_inputs, details
from audit_planner_learning_readout import original_parser
from audit_matched_planner_readout import interaction_ci
from format_recovery import explicit_messages

LOCAL = ROOT / 'outputs/contribution1_deterministic_cross_20261127_v1'
REFERENCE = ROOT / 'outputs/contribution1_deterministic_repeat_20261127_v1'
PRIOR = ROOT / 'outputs/contribution1_seed_replication_20261127_v1/results'
CONFIG = ROOT / 'configs/contribution1_deterministic_cross_20261127.json'
TOKENIZER = ROOT / 'outputs/contribution2_resource_credit_20261127_v2/tokenizer'
MODES = ('raw', 'contract')
ARMS = tuple(f'{m}_sft/{c}' for m in MODES for c in MODES)
CELLS = ((42, 42), (42, 43), (43, 42), (43, 43))


def factorial(outcomes):
    """All contrasts use aligned task groups, never independently sampled cells."""
    import numpy as np
    keyed = {cell: {r['sample_id']: r for r in records} for cell, records in outcomes.items()}
    assert set(keyed) == set(CELLS)
    assert all(set(k) == set(keyed[(42, 42)]) for k in keyed.values())
    groups = defaultdict(list)
    for sid, row in keyed[(42, 42)].items():
        if row['variant'] == 'none':
            continue
        y = {cell: int(records[sid]['faithful_success']) for cell, records in keyed.items()}
        groups[row['group_id']].append(y[(43, 43)] - y[(42, 43)] - y[(43, 42)] + y[(42, 42)])
    assert len(groups) == 24 and {len(v) for v in groups.values()} == {2}
    values = np.array([sum(v) / len(v) for v in groups.values()])
    boots = np.random.default_rng(20261126).choice(values, (10000, len(values))).mean(1)
    return dict(
        order43_minus42_by_rng={str(r): paired(outcomes[(43, r)], outcomes[(42, r)]) for r in (42, 43)},
        rng43_minus42_by_order={str(o): paired(outcomes[(o, 43)], outcomes[(o, 42)]) for o in (42, 43)},
        interaction=dict(delta=float(values.mean()), ci95=list(np.quantile(boots, [.025, .975])), groups=24,
                         meaning='Order effect at RNG43 minus order effect at RNG42; exploratory task-group interval.'))


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--folder', type=Path, default=LOCAL / 'results')
    p.add_argument('--inputs-only', action='store_true')
    args = p.parse_args()
    folder = args.folder
    cfg = load_json(CONFIG)
    _, prior, rows, panel, cache, inputs, render, encode, input_info = audit_inputs(PRIOR, TOKENIZER)
    receipt = load_json(folder / 'snapshot_receipt.json' if args.inputs_only else LOCAL / 'receipt.json')
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name
    deployment = load_json(LOCAL / 'deployment.json')
    with zipfile.ZipFile(LOCAL / 'run_source_bytes.zip') as archive:
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        assert json.loads(archive.read(CONFIG.relative_to(ROOT).as_posix())) == cfg
    protocol = load_json(folder / 'protocol.json')
    assert protocol['config'] == cfg and protocol['config_sha256'] == sha(CONFIG)
    for name, digest in protocol['source_sha256'].items():
        assert deployment['source_sha256']['scripts/research_followup/' + name] == digest
        assert sha(Path(__file__).with_name(name)) == digest, name
    for name, digest in cfg['replication_receipt'].items():
        assert sha(PRIOR / name) == digest, name
    for key in ('input_sha256', 'data_sha256', 'model_sha256', 'initial_adapter_sha256', 'train_sample_ids'):
        assert protocol[key] == prior[key], key
    assert protocol['eval_sample_ids'] == prior['independent_sample_ids']
    expected_cells = [dict(label='calibration43', order_seed=43, torch_seed=43, calibration=True)] + [
        dict(label=f'order{o}_rng{r}', order_seed=o, torch_seed=r, calibration=False)
        for o, r in CELLS if (o, r) != (43, 43)]
    assert cfg['training_cells'] == expected_cells and cfg['training_inputs'] == list(MODES)
    assert cfg['deterministic_algorithms'] and cfg['training_sdpa_backend'] == 'math'
    assert cfg['cublas_workspace_config'] == ':4096:8'
    assert protocol['new_auxiliary_calls'] == 0 and protocol['expected_new_evaluations'] == 864
    for seed in (42, 43):
        order = list(prior['train_sample_ids'])
        random.Random(seed).shuffle(order)
        assert protocol['planned_orders'][str(seed)] == order
    info = dict(status='inputs_verified', prior_input_audit=input_info, used_training_representations=192,
                source_files_verified=len(deployment['source_sha256']), expected_new_evaluations=864,
                new_auxiliary_calls=0, config_sha256=sha(CONFIG))
    if args.inputs_only:
        write_json(LOCAL / 'input_audit.json', info)
        print(json.dumps({k: v for k, v in info.items() if k != 'prior_input_audit'}))
        return

    assert not (folder / 'failure.json').exists()
    done = load_json(folder / 'completion.json')
    results = load_json(folder / 'results.json')
    assert done['status'] == results['status'] == 'complete'
    assert done['results_sha256'] == sha(folder / 'results.json') and done['calls_sha256'] == sha(folder / 'calls.jsonl')
    assert results['calls'] == 864 and results['new_auxiliary_calls'] == 0
    ref = REFERENCE / 'results'
    for name, digest in load_json(REFERENCE / 'receipt.json').items():
        assert sha(ref / name) == digest, name
    assert load_json(REFERENCE / 'readout_audit.json')['status'] == 'complete_replay_verified'
    ref_protocol = load_json(ref / 'protocol.json')
    assert ref_protocol['config_sha256'] == cfg['expected_calibration_config_sha256']
    dependency = load_json(folder / 'dependency_verified.json')
    assert dependency == {key + '_sha256': sha(ref / (key + '.json')) for key in ('completion', 'protocol', 'calibration')}
    for key in ('model', 'epochs', 'learning_rate', 'lora_rank', 'lora_alpha', 'lora_dropout', 'target_modules',
                'gradient_accumulation_steps', 'weight_decay', 'gradient_checkpointing', 'initial_planner_adapter',
                'max_new_tokens', 'max_seq_len', 'deterministic_algorithms', 'training_sdpa_backend', 'cublas_workspace_config'):
        assert cfg[key] == ref_protocol['config'][key], key
    assert all(x['exact_weight_match'] for x in load_json(ref / 'calibration.json').values())
    trained, runtime, steps_by_arm = {}, {}, {}
    for cell in cfg['training_cells']:
        for mode in MODES:
            label = cell['label'] + '/' + mode + '_sft'
            dest = folder / label
            t, steps, run = load_json(dest / 'training.json'), read_rows(dest / 'train_steps.jsonl'), load_json(dest / 'runtime.json')
            assert t['status'] == 'complete' and t['steps'] == t['planned_steps'] == len(steps) == 24
            assert t['examples_seen'] == 96 and t['trainable_parameters'] == 11796480
            assert [sid for step in steps for sid in step['sample_ids']] == protocol['planned_orders'][str(cell['order_seed'])]
            tokens = dict(prompt=0, completion=0)
            for i, step in enumerate(steps):
                assert step['step'] == i + 1 and len(step['sample_ids']) == 4
                assert all(math.isfinite(step[k]) and step[k] >= 0 for k in ('loss', 'grad_norm', 'seconds', 'elapsed_seconds'))
                for sid in step['sample_ids']:
                    item = inputs[(mode, sid)]
                    tokens['prompt'] += item['prompt_tokens']
                    tokens['completion'] += len(item['answer_ids'])
                assert step['tokens'] == tokens
            assert t['tokens'] == tokens
            assert {f.name: sha(f) for f in (dest / 'adapter').iterdir() if f.is_file()} == t['adapter_sha256']
            assert run['deterministic'] is True and run['cublas'] == ':4096:8' and run['training_sdpa'] == 'math' and run['attn'] == 'sdpa'
            trained[label], runtime[label], steps_by_arm[label] = t, run, steps
    assert trained == results['training']
    import numpy as np
    from safetensors.numpy import load_file
    calibration = load_json(folder / 'calibration.json')
    assert calibration == results['calibration'] and len(calibration) == 2
    for mode in MODES:
        label = 'calibration43/' + mode + '_sft'
        previous = ref / ('repeatB43/' + mode + '_sft')
        left = load_file(str(folder / label / 'adapter/adapter_model.safetensors'))
        right = load_file(str(previous / 'adapter/adapter_model.safetensors'))
        assert left.keys() == right.keys() and len(left) == 288
        assert all(np.array_equal(left[k], right[k]) and left[k].dtype == right[k].dtype for k in left)
        assert runtime[label] == load_json(previous / 'runtime.json')
        assert all(x['loss'] == y['loss'] and x['grad_norm'] == y['grad_norm'] and x['tokens'] == y['tokens']
                   for x, y in zip(steps_by_arm[label], read_rows(previous / 'train_steps.jsonl')))
        logged = calibration[label]
        assert logged['exact_weight_match'] and logged['tensors'] == 288
        assert logged['max_abs_weight_difference'] == logged['max_loss_difference'] == 0
        assert logged['new_adapter_sha256'] == trained[label]['adapter_sha256']
        assert logged['old_adapter_sha256'] == load_json(previous / 'training.json')['adapter_sha256']
    calls, ref_calls = read_rows(folder / 'calls.jsonl'), read_rows(ref / 'calls.jsonl')
    expected = {(r['sample_id'], f'order{o}_rng{rng}/' + arm) for r in panel for o, rng in CELLS[:-1] for arm in ARMS}
    assert len(calls) == len(expected) == 864 and {(r['sample_id'], r['arm']) for r in calls} == expected
    assert len(ref_calls) == 288
    parser, parser_sha = original_parser()
    grouped = defaultdict(list)
    for call in calls + ref_calls:
        row = rows[call['sample_id']]
        cell = (call['order_seed'], call['torch_seed'])
        suffix = call['arm'].split('/', 1)[1]
        assert call['cohort'] == 'independent' and cell in CELLS and suffix in ARMS
        assert call['arm'].split('/')[0] == ('repeatB43' if cell == (43, 43) else f'order{cell[0]}_rng{cell[1]}')
        condition = suffix.split('/')[-1]
        auxiliary = None if condition == 'raw' else cache[(row['sample_id'], condition)]['raw']
        messages = explicit_messages(row, auxiliary)
        assert call['messages'] == messages and call['cost']['calls'] == 1
        assert call['cost']['prompt_tokens'] == len(encode(render(messages)))
        assert 0 < call['cost']['output_tokens'] <= 384 and math.isfinite(call['cost']['seconds']) and call['cost']['seconds'] >= 0
        if call['cap_hit']:
            assert call['cost']['output_tokens'] == 384
        candidate = parser(call['raw'], public_row(row))
        assert candidate == call['plan'] and evaluate_plan(row, candidate) == call['outcome']
        grouped[(cell, suffix)].append(call)
    outcomes, summaries, costs = {}, {}, {}
    for (cell, arm), records in grouped.items():
        label = f'order{cell[0]}_rng{cell[1]}/' + arm
        assert len(records) == 72 and {r['sample_id'] for r in records} == set(protocol['eval_sample_ids'])
        outcomes[(cell, arm)] = [r['outcome'] for r in records]
        summaries[label] = summarize(outcomes[(cell, arm)])
        reported = load_json(ref / 'results.json')['arms']['repeatB43/' + arm] if cell == (43, 43) else results['arms'][label]
        assert summaries[label] == reported
        auxiliary = [] if arm.endswith('/raw') else [cache[(r['sample_id'], 'contract')] for r in records]
        costs[label] = dict(planner=totals(records), auxiliary=totals(auxiliary), total=totals(records + auxiliary))
    assert len(grouped) == 16
    audit = dict(status='complete_replay_verified', input_audit=info, files_verified=len(receipt), calibration=calibration,
                 training=trained, runtime=runtime, records_replayed=864, reused_records_replayed=288, parser_sha256=parser_sha,
                 summaries=summaries, system_costs=costs,
                 factorial={arm: factorial({cell: outcomes[(cell, arm)] for cell in CELLS}) for arm in ARMS},
                 input_training_interaction={f'order{o}_rng{r}': interaction_ci({arm: outcomes[((o, r), arm)] for arm in ARMS}, 'sft') for o, r in CELLS},
                 matched_minus_raw={f'order{o}_rng{r}': paired(outcomes[((o, r), 'contract_sft/contract')], outcomes[((o, r), 'raw_sft/raw')]) for o, r in CELLS},
                 breakdown={f'order{cell[0]}_rng{cell[1]}/' + arm: details(rs, rows) for (cell, arm), rs in grouped.items()},
                 caveats=['Two fixed levels and exposed dev; no population-level seed inference or model selection.',
                          'Numerical settings are a bundle; the old nondeterministic cells are not factorial controls.',
                          'Shared seed42 compiler and initialization; not independently repeated end-to-end systems.',
                          'Fresh-process calibration is on the same server/software; not cross-machine reproducibility.'])
    write_json(LOCAL / 'readout_audit.json', audit)
    print(json.dumps(dict(status=audit['status'],summaries=summaries,factorial=audit['factorial']), indent=2))


if __name__ == '__main__':
    main()
