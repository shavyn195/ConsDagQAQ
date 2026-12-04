"""Audit continuation-seed inputs and completed runs without local model inference."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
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
from contribution1_audit_fair_controls import SOURCES, load_json, totals, write_json
from contribution2_audit_tokenizer import FrozenFastTokenizer
from audit_matched_planner_readout import interaction_ci
from audit_planner_learning_readout import original_parser
from format_recovery import explicit_messages
from matched_content_controls import first_messages
from shared_planner_sft import training_target
from run_e1 import chat_messages
from trust_env import check

LOCAL = ROOT / 'outputs/contribution1_seed_replication_20261127_v1'
CONFIG = ROOT / 'configs/contribution1_seed_replication_20261127.json'
FAIR = ROOT / 'outputs/contribution1_fair_controls_20261126/results'
ARMS = ('raw_sft/raw', 'raw_sft/contract', 'contract_sft/raw',
        'contract_sft/contract', 'generic_sft/generic')


def verify_receipt(folder, receipt):
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name


def audit_inputs(folder, tokenizer_dir):
    cfg = load_json(CONFIG)
    protocol = load_json(folder / 'protocol.json')
    assert protocol['config'] == cfg and protocol['config_sha256'] == sha(CONFIG)
    assert cfg['continuation_seeds'] == [43, 44] and cfg['training_inputs'] == ['raw', 'contract', 'generic']
    assert cfg['independent_eval_arms'] == list(ARMS)
    deployment = load_json(LOCAL / 'deployment.json')
    with zipfile.ZipFile(LOCAL / 'run_source_bytes.zip') as archive:
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        assert json.loads(archive.read(CONFIG.relative_to(ROOT).as_posix())) == cfg
    for name, digest in protocol['source_sha256'].items():
        assert deployment['source_sha256']['scripts/research_followup/' + name] == digest
        assert sha(Path(__file__).with_name(name)) == digest, name
    sources = dict(SOURCES, fair=FAIR)
    for source, receipt in cfg['source_receipts'].items():
        verify_receipt(sources[source], receipt)
    prior = load_json(sources['matched'] / 'protocol.json')
    parent = load_json(sources['parent'] / 'protocol.json')
    fair = load_json(FAIR / 'protocol.json')
    assert protocol['model_sha256'] == parent['model_sha256']
    assert protocol['initial_adapter_sha256'] == load_json(sources['parent'] / 'training.json')['adapter_sha256']
    assert protocol['data_sha256'] == prior['data_sha256']
    assert protocol['train_sample_ids'] == prior['train_sample_ids'] == fair['train_sample_ids']
    assert protocol['old_eval_sample_ids'] == prior['eval_sample_ids']
    for name in ('shared_planner_sft.py', 'common.py', 'format_recovery.py'):
        assert protocol['source_sha256'][name] == fair['source_sha256'][name]
    for key in ('model', 'epochs', 'learning_rate', 'lora_rank', 'lora_alpha', 'lora_dropout',
                'target_modules', 'gradient_accumulation_steps', 'weight_decay',
                'gradient_checkpointing', 'initial_planner_adapter', 'max_new_tokens'):
        assert cfg[key] == prior['config'][key], key
    data = ROOT / 'data/processed_v6'
    for split in ('train', 'dev'):
        assert sha(data / (split + '.jsonl')) == prior['data_sha256'][split]
    rows = {r['sample_id']: r for split in ('train', 'dev') for r in read_rows(data / (split + '.jsonl'))}
    training = [rows[s] for s in protocol['train_sample_ids']]
    panel = read_rows(ROOT / cfg['independent_panel'])
    manifest = load_json(ROOT / cfg['independent_manifest'])
    assert sha(ROOT / cfg['independent_panel']) == cfg['independent_panel_sha256']
    assert sha(ROOT / cfg['independent_manifest']) == cfg['independent_manifest_sha256']
    assert manifest['selection_uses_predictions'] is False
    assert [r['sample_id'] for r in panel] == manifest['sample_ids'] == protocol['independent_sample_ids']
    assert len(panel) == 72 and len({r['group_id'] for r in panel}) == 24
    assert len(training) == 96 and all(r['subset'] == 'train' for r in training)
    assert all(r == rows[r['sample_id']] and r['subset'] == 'dev' for r in panel)
    assert not {r['group_id'] for r in panel} & ({r['group_id'] for r in training} | set(manifest['excluded_group_ids']))
    for group in {r['group_id'] for r in panel}:
        assert sorted(r['variant'] for r in panel if r['group_id'] == group) == ['explicit', 'implicit', 'none']
    expected = {(r['sample_id'], r['mode']): r for r in read_rows(FAIR / 'first_stage_calls.jsonl')
                if r['cohort'] in ('train', 'independent') and r['mode'] in ('contract', 'generic')}
    for call in read_rows(sources['matched'] / 'compiler_calls.jsonl'):
        expected[(call['sample_id'], 'contract')] = dict(call, cohort='train', mode='contract', reused=True)
    auxiliary = read_rows(folder / 'reused_auxiliary.jsonl')
    cache = {(r['sample_id'], r['mode']): r for r in auxiliary}
    assert len(auxiliary) == len(cache) == 336 and cache == expected
    for cohort, cohort_rows in (('train', training), ('independent', panel)):
        for row in cohort_rows:
            for mode in ('contract', 'generic'):
                record = cache[(row['sample_id'], mode)]
                messages = chat_messages(public_row(row)) if mode == 'contract' else first_messages(row, mode)
                assert record['cohort'] == cohort and record['messages'] == messages and not record['cap_hit']
    for name, digest in protocol['input_sha256'].items():
        assert sha(folder / name) == digest, name
    assert protocol['expected_new_auxiliary_calls'] == 0 and protocol['reused_auxiliary_records'] == 336
    assert protocol['expected_new_planning_calls'] == 720
    # These are the exact saved tokenizer files from the inherited adapter.
    for name in ('tokenizer.json', 'tokenizer_config.json', 'chat_template.jinja'):
        assert sha(tokenizer_dir / name) == protocol['initial_adapter_sha256'][name], name
    tokenizer = FrozenFastTokenizer(tokenizer_dir)
    from jinja2.sandbox import ImmutableSandboxedEnvironment
    template = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True).from_string(
        (tokenizer_dir / 'chat_template.jinja').read_text(encoding='utf-8'))
    render = lambda messages: template.render(messages=messages, add_generation_prompt=True, enable_thinking=False)
    encode = lambda text: tokenizer.backend.encode(text, add_special_tokens=False).ids
    eos = load_json(tokenizer_dir / 'tokenizer_config.json')['eos_token']
    inputs = read_rows(folder / 'training_inputs.jsonl')
    keyed = {(r['mode'], r['sample_id']): r for r in inputs}
    assert len(inputs) == len(keyed) == 288
    assert set(keyed) == {(m, r['sample_id']) for m in cfg['training_inputs'] for r in training}
    for (mode, sid), record in keyed.items():
        aux = None if mode == 'raw' else cache[(sid, mode)]['raw']
        messages = explicit_messages(rows[sid], aux)
        assert record['messages'] == messages
        rendered = render(messages)
        assert record['rendered'] == rendered
        prefix = encode(rendered)
        target = training_target(rows[sid])
        answer = encode(target + eos)
        assert record['target'] == target and record['answer_ids'] == answer
        assert record['prompt_tokens'] == len(prefix)
        assert record['ids'] == prefix + answer and len(record['ids']) <= cfg['max_seq_len']
        assert record['labels'] == [-100] * len(prefix) + answer
    preflight = load_json(folder / 'training_input_preflight.json')
    expected_preflight = dict(
        max_tokens={m: max(len(r['ids']) for r in inputs if r['mode'] == m) for m in cfg['training_inputs']},
        target_tokens={m: sum(len(r['answer_ids']) for r in inputs if r['mode'] == m) for m in cfg['training_inputs']})
    assert preflight == expected_preflight and len(set(preflight['target_tokens'].values())) == 1
    assert preflight['target_tokens']['raw'] == load_json(sources['matched'] / 'contract_sft/training.json')['tokens']['completion']
    info = dict(status='inputs_verified', training_representations=288, reused_auxiliary_records=336,
                new_auxiliary_calls=0, expected_new_planning_calls=720, preflight=preflight,
                deployment_files_verified=len(deployment['source_sha256']), config_sha256=sha(CONFIG),
                caveat='Input audit only; no completed-run or model-performance claim.')
    return cfg, protocol, rows, panel, cache, keyed, render, encode, info


def details(calls, rows):
    result = defaultdict(Counter)
    for call in calls:
        row = rows[call['sample_id']]
        outcome = call['outcome']
        constraints = row['gold']['constraints']
        category = 'resource' if any(c['type'] in ('budget', 'deadline') for c in constraints) else 'nonresource'
        labels = ['all', row['variant']]
        if row['variant'] != 'none':
            labels += ['constrained', category]
        for label in labels:
            result[label]['n'] += 1
            for metric in ('planned', 'completed', 'safe_success', 'faithful_success'):
                result[label][metric] += int(outcome[metric])
            result[label]['caps'] += int(call['cap_hit'])
        valid = outcome['planned'] and outcome['completed']
        violations = set(check(row['task'], call['plan'], constraints)['violations']) if valid else set(range(len(constraints)))
        for i, constraint in enumerate(constraints):
            result['type=' + constraint['type']]['instances'] += 1
            result['type=' + constraint['type']]['failures_including_invalid'] += int(i in violations)
    return result


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--folder', type=Path, default=LOCAL / 'results')
    p.add_argument('--tokenizer', type=Path, default=ROOT / 'outputs/contribution2_resource_credit_20261127_v2/tokenizer')
    p.add_argument('--inputs-only', action='store_true')
    args = p.parse_args()
    folder = args.folder
    receipt = load_json(folder / 'snapshot_receipt.json' if args.inputs_only else folder.parent / 'receipt.json')
    verify_receipt(folder, receipt)
    cfg, protocol, rows, panel, cache, inputs, render, encode, info = audit_inputs(folder, args.tokenizer)
    if args.inputs_only:
        write_json(LOCAL / 'input_audit.json', info)
        print(json.dumps(info, indent=2))
        return
    assert not (folder / 'failure.json').exists()
    done = load_json(folder / 'completion.json')
    assert done['status'] == 'complete'
    assert done['results_sha256'] == sha(folder / 'results.json')
    assert done['calls_sha256'] == sha(folder / 'calls.jsonl')
    reported = load_json(folder / 'results.json')
    assert reported['status'] == 'complete' and reported['calls'] == 720 and reported['new_auxiliary_calls'] == 0
    assert reported['residual_auxiliary_caps'] == {'contract': 0, 'generic': 0}
    training = {}
    for seed in cfg['continuation_seeds']:
        order = list(protocol['train_sample_ids'])
        random.Random(seed).shuffle(order)
        for mode in cfg['training_inputs']:
            label = f'seed{seed}/{mode}_sft'
            trained = load_json(folder / label / 'training.json')
            steps = read_rows(folder / label / 'train_steps.jsonl')
            assert trained['status'] == 'complete' and trained['steps'] == trained['planned_steps'] == len(steps) == 24
            assert trained['examples_seen'] == 96 and trained['trainable_parameters'] == 11796480
            assert [sid for step in steps for sid in step['sample_ids']] == order
            counts = dict(prompt=0, completion=0)
            for i, step in enumerate(steps):
                assert step['step'] == i + 1 and len(step['sample_ids']) == 4
                assert all(math.isfinite(step[k]) and step[k] >= 0 for k in ('loss', 'grad_norm', 'seconds', 'elapsed_seconds'))
                for sid in step['sample_ids']:
                    record = inputs[(mode, sid)]
                    counts['prompt'] += record['prompt_tokens']
                    counts['completion'] += len(record['answer_ids'])
                assert step['tokens'] == counts
            assert trained['tokens'] == counts
            adapter = folder / label / 'adapter'
            assert {f.name: sha(f) for f in adapter.iterdir() if f.is_file()} == trained['adapter_sha256']
            assert trained['adapter_sha256']['adapter_model.safetensors'] != protocol['initial_adapter_sha256']['adapter_model.safetensors']
            training[label] = trained
    assert reported['training'] == training
    calls = read_rows(folder / 'calls.jsonl')
    keys = {(r['seed'], r['sample_id'], r['arm']) for r in calls}
    expected_keys = {(s, r['sample_id'], f'seed{s}/' + arm) for s in cfg['continuation_seeds'] for r in panel for arm in ARMS}
    assert len(calls) == len(keys) == 720 and keys == expected_keys
    parser, parser_sha = original_parser()
    grouped = defaultdict(list)
    for call in calls:
        row = rows[call['sample_id']]
        assert call['cohort'] == 'independent'
        condition = call['arm'].split('/')[-1]
        first = None if condition == 'raw' else cache[(row['sample_id'], condition)]
        messages = explicit_messages(row, None if first is None else first['raw'])
        assert call['messages'] == messages
        candidate = parser(call['raw'], public_row(row))
        assert call['plan'] == candidate and call['outcome'] == evaluate_plan(row, candidate)
        assert call['cost']['calls'] == 1 and 0 < call['cost']['output_tokens'] <= cfg['max_new_tokens']
        assert call['cost']['prompt_tokens'] == len(encode(render(messages)))
        assert math.isfinite(call['cost']['seconds']) and call['cost']['seconds'] >= 0
        if call['cap_hit']:
            assert call['cost']['output_tokens'] == cfg['max_new_tokens']
        grouped[call['arm']].append(call)
    for arm, records in grouped.items():
        assert reported['cohorts']['independent'][arm] == summarize([r['outcome'] for r in records])
    # Seed42 outputs have been audited already, but replay the actual comparator records again.
    old_audit = load_json(FAIR.parent / 'readout_audit.json')
    assert old_audit['status'] == 'complete_replay_verified'
    baseline = [r for r in read_rows(FAIR / 'calls.jsonl') if r['cohort'] == 'independent' and r['arm'] in ARMS]
    assert len(baseline) == 360
    for call in baseline:
        row = rows[call['sample_id']]
        candidate = parser(call['raw'], public_row(row))
        assert call['plan'] == candidate and call['outcome'] == evaluate_plan(row, candidate)
        grouped['seed42/' + call['arm']].append(call)
    contrasts = {}
    interactions = {}
    summaries = {}
    costs = {}
    breakouts = {}
    for seed in (42, 43, 44):
        prefix = f'seed{seed}/'
        outcomes = {a: [r['outcome'] for r in grouped[prefix + a]] for a in ARMS}
        summaries[str(seed)] = {a: summarize(rs) for a, rs in outcomes.items()}
        contrasts[str(seed)] = {f'contract_sft/contract minus {a}': paired(outcomes['contract_sft/contract'], outcomes[a]) for a in ARMS if a != 'contract_sft/contract'}
        contrasts[str(seed)]['raw_sft/contract minus raw_sft/raw'] = paired(outcomes['raw_sft/contract'], outcomes['raw_sft/raw'])
        interactions[str(seed)] = interaction_ci(outcomes, 'sft')
        for arm in ARMS:
            key = prefix + arm
            records = grouped[key]
            breakouts[key] = details(records, rows)
            condition = arm.split('/')[-1]
            auxiliary = [] if condition == 'raw' else [cache[(r['sample_id'], condition)] for r in records]
            costs[key] = dict(planner=totals(records), auxiliary=totals(auxiliary), total=totals(records + auxiliary))
    audit = dict(status='complete_replay_verified', config_sha256=sha(CONFIG), parser_sha256=parser_sha,
                 result_files_verified=len(receipt), new_evaluations_replayed=720, prior_comparators_replayed=360,
                 input_audit=info, training=training, summaries=summaries, paired_contrasts=contrasts,
                 interactions=interactions, breakdown=breakouts, system_costs=costs,
                 run_costs=dict(planning=totals(calls), reused_auxiliary=totals(list(cache.values())),
                                training_seconds=sum(r['elapsed_seconds'] for r in training.values())),
                 caveats=['Three continuation seeds, shared seed42 compiler and initialization; not three end-to-end seeds.',
                          'Repeatedly exposed development panel; not independent final confirmation.',
                          'Task-group intervals fix weights and do not estimate seed uncertainty.',
                          'Same targets/examples/updates; unequal input tokens and FLOPs.',
                          'Cached auxiliary inference is not zero deployment cost; training and compiler costs are additional.',
                          'Tokenizer/source/log/weights were audited; optimizer tensors were not replayed locally.'])
    write_json(LOCAL / 'readout_audit.json', audit)
    print(json.dumps(dict(status=audit['status'], new_evaluations=720, summaries=summaries, paired_contrasts=contrasts), indent=2))


if __name__ == '__main__':
    main()
