"""Replay the frozen contribution-1 experiment without torch or new inference."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import random
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from format_recovery import explicit_messages
from matched_content_controls import first_messages
from run_e1 import chat_messages, score, strict_parse
from audit_planner_learning_readout import original_parser

SOURCES = {
    'parent': ROOT / 'outputs/shared_planner_learning_20261126/results',
    'matched': ROOT / 'outputs/matched_planner_sft_inputs_20261126/results',
    'content': ROOT / 'outputs/matched_content_controls_resume_20261126/results',
    'fixed': ROOT / 'outputs/local_planning_20261126/gpu-fixed-planner',
}
CONFIG = ROOT / 'configs/contribution1_fair_controls_20261126.json'
LOCAL = ROOT / 'outputs/contribution1_fair_controls_20261126'


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def totals(calls):
    """Sum all calls, including failed/capped ones; latency is observed, not normalized."""
    return {field: sum(r['cost'].get(field, 0) for r in calls)
            for field in ('calls', 'prompt_tokens', 'output_tokens', 'seconds')}


def checked_sources():
    cfg = load_json(CONFIG)
    for label, receipts in cfg['source_receipts'].items():
        for name, digest in receipts.items():
            assert sha(SOURCES[label] / name) == digest, (label, name)
    prior = load_json(SOURCES['matched'] / 'protocol.json')
    assert sha(ROOT / 'src/run_e1.py') in load_json(SOURCES['fixed'] / 'protocol.json')['source_sha256'].values()
    for split, digest in prior['data_sha256'].items():
        assert sha(ROOT / 'data/processed_v6' / (split + '.jsonl')) == digest, split
    all_rows = {r['sample_id']: r for split in ('train', 'dev')
                for r in read_rows(ROOT / 'data/processed_v6' / (split + '.jsonl'))}
    panel_file = ROOT / cfg['independent_panel']
    manifest_file = ROOT / cfg['independent_manifest']
    assert sha(panel_file) == cfg['independent_panel_sha256']
    assert sha(manifest_file) == cfg['independent_manifest_sha256']
    manifest, panel = load_json(manifest_file), read_rows(panel_file)
    assert manifest['selection_uses_predictions'] is False
    assert [r['sample_id'] for r in panel] == manifest['sample_ids']
    assert all(r == all_rows[r['sample_id']] and r['subset'] == 'dev' for r in panel)
    assert len(panel) == 72 and len({r['group_id'] for r in panel}) == 24
    assert not {r['group_id'] for r in panel} & set(manifest['excluded_group_ids'])
    for group in {r['group_id'] for r in panel}:
        assert sorted(r['variant'] for r in panel if r['group_id'] == group) == ['explicit', 'implicit', 'none']
    prior_cache = {(r['sample_id'], r['mode']): r
                   for r in read_rows(SOURCES['content'] / 'first_stage_calls.jsonl')}
    for call in read_rows(SOURCES['fixed'] / 'calls.jsonl'):
        if call['call'].endswith('_first'):
            mode = call['call'][:-6]
            prior_cache[(call['sample_id'], 'contract' if mode == 'sft' else mode)] = call
    cohorts = {
        'train': [all_rows[s] for s in prior['train_sample_ids']],
        'independent': panel,
        'exposed_dev': [all_rows[s] for s in prior['eval_sample_ids']],
    }
    assert not {r['group_id'] for r in panel} & {r['group_id'] for r in cohorts['train'] + cohorts['exposed_dev']}
    auxiliary_tasks = []
    for cohort, rows in cohorts.items():
        modes = ('generic', 'pe') if cohort == 'train' else ('generic', 'pe', 'contract')
        for index, row in enumerate(rows):
            for mode in modes[index % len(modes):] + modes[:index % len(modes)]:
                messages = chat_messages(public_row(row)) if mode == 'contract' else first_messages(row, mode)
                previous = prior_cache.get((row['sample_id'], mode))
                if previous is not None:
                    assert previous['messages'] == messages
                auxiliary_tasks.append((cohort, row, mode, messages, previous))
    assert len(auxiliary_tasks) == 840
    assert sum(old is None or old['cap_hit'] for _, _, _, _, old in auxiliary_tasks) == 370
    parser, parser_sha = original_parser()
    prior_calls = read_rows(SOURCES['matched'] / 'calls.jsonl')
    prior_plans = read_rows(SOURCES['matched'] / 'decisions.jsonl')
    old_receipt = load_json(SOURCES['matched'].parent / 'receipt.json')
    assert sha(SOURCES['matched'] / 'decisions.jsonl') == old_receipt['decisions.jsonl']
    prior_keyed = {(r['sample_id'], r['arm']): r for r in prior_plans}
    assert len(prior_keyed) == len(prior_plans) == len(prior_calls) == 576
    for call in prior_calls:
        row = all_rows[call['sample_id']]
        saved = prior_keyed[(call['sample_id'], call['arm'])]
        candidate = parser(call['raw'], public_row(row))
        assert candidate == saved['plan']
        assert evaluate_plan(row, candidate) == saved['outcome']
    return cfg, cohorts, auxiliary_tasks, parser, parser_sha, prior_plans


def main():
    arg = argparse.ArgumentParser()
    arg.add_argument('--folder', type=Path, default=LOCAL / 'results')
    arg.add_argument('--inputs-only', action='store_true')
    args = arg.parse_args()
    cfg, cohorts, auxiliary_tasks, parser, parser_sha, prior_plans = checked_sources()
    if args.inputs_only:
        result = dict(status='inputs_verified', auxiliary_records=840, expected_new_auxiliary_calls=370,
                      previous_plans_replayed=576, independent_groups=24, independent_rows=72,
                      parser_sha256=parser_sha, config_sha256=sha(CONFIG),
                      caveat='This is an input/replay audit, not a new experiment result.')
        write_json(LOCAL / 'input_audit.json', result)
        print(json.dumps(result))
        return

    folder = args.folder
    receipt = load_json(folder.parent / 'receipt.json')
    for name, digest in receipt.items():
        assert sha(folder / name) == digest, name
    deployment = load_json(folder.parent / 'deployment.json')
    with zipfile.ZipFile(folder.parent / 'run_source_bytes.zip') as archive:
        import hashlib
        for name, digest in deployment['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest, name
        assert json.loads(archive.read('configs/contribution1_fair_controls_20261126.json')) == cfg
    protocol = load_json(folder / 'protocol.json')
    assert protocol['config'] == cfg and protocol['config_sha256'] == sha(CONFIG)
    assert protocol['train_sample_ids'] == [r['sample_id'] for r in cohorts['train']]
    assert protocol['old_eval_sample_ids'] == [r['sample_id'] for r in cohorts['exposed_dev']]
    assert protocol['independent_sample_ids'] == [r['sample_id'] for r in cohorts['independent']]
    done = load_json(folder / 'completion.json')
    assert done['status'] == 'complete'
    assert done['results_sha256'] == sha(folder / 'results.json')
    assert done['calls_sha256'] == sha(folder / 'calls.jsonl')
    first_done = load_json(folder / 'first_stage_complete.json')
    assert first_done['sha256'] == sha(folder / 'first_stage_calls.jsonl')
    auxiliary = read_rows(folder / 'first_stage_calls.jsonl')
    assert len(auxiliary) == len(auxiliary_tasks)
    cache = {}
    for record, (cohort, row, mode, messages, previous) in zip(auxiliary, auxiliary_tasks):
        assert (record['sample_id'], record['mode'], record['cohort']) == (row['sample_id'], mode, cohort)
        assert record['messages'] == messages
        reusable = previous is not None and not previous['cap_hit']
        assert record['reused'] == reusable
        assert record['prior_was_capped'] == bool(previous and previous['cap_hit'])
        if reusable:
            assert record['raw'] == previous['raw'] and record['cost'] == previous['cost']
            assert not record['cap_hit']
        assert record['cost']['calls'] == 1
        assert record['cost']['output_tokens'] <= (384 if reusable else 2048)
        cache[(record['sample_id'], mode)] = record
    assert len(cache) == 840 and sum(not r['reused'] for r in auxiliary) == 370
    assert first_done['records'] == 840 and first_done['new_calls'] == 370
    assert first_done['residual_caps'] == sum(r['cap_hit'] for r in auxiliary)

    expected_order = list(protocol['train_sample_ids'])
    random.Random(cfg['seed']).shuffle(expected_order)
    training = {}
    for arm in ('generic_sft', 'pe_sft'):
        steps = read_rows(folder / arm / 'train_steps.jsonl')
        trained = load_json(folder / arm / 'training.json')
        assert trained['status'] == 'complete' and trained['steps'] == trained['planned_steps'] == len(steps) == 24
        assert trained['examples_seen'] == 96
        assert [sid for step in steps for sid in step['sample_ids']] == expected_order
        assert [step['step'] for step in steps] == list(range(1, 25))
        assert trained['tokens'] == steps[-1]['tokens']
        matched_training = load_json(SOURCES['matched'] / 'contract_sft/training.json')
        assert trained['tokens']['completion'] == matched_training['tokens']['completion']
        assert trained['trainable_parameters'] == matched_training['trainable_parameters']
        training[arm] = trained
    preflight = load_json(folder / 'training_input_preflight.json')
    assert max(preflight['max_tokens'].values()) <= cfg['max_seq_len']
    assert len(set(preflight['target_tokens'].values())) == 1

    calls = read_rows(folder / 'calls.jsonl')
    assert len(calls) == 720
    keyed = {(r['cohort'], r['sample_id'], r['arm']): r for r in calls}
    expected_keys = {(cohort, row['sample_id'], arm)
                     for cohort in ('independent', 'exposed_dev') for row in cohorts[cohort]
                     for arm in cfg['independent_eval_arms' if cohort == 'independent' else 'old_eval_arms']}
    assert set(keyed) == expected_keys and len(keyed) == 720
    all_rows = {r['sample_id']: r for rows in cohorts.values() for r in rows}
    groups = defaultdict(list)
    breakouts = defaultdict(lambda: defaultdict(Counter))
    system_costs = {}
    for call in calls:
        row = all_rows[call['sample_id']]
        condition = call['arm'].split('/')[1]
        first = None if condition == 'raw' else cache[(call['sample_id'], condition)]
        assert call['messages'] == explicit_messages(row, None if first is None else first['raw'])
        candidate = parser(call['raw'], public_row(row))
        assert candidate == call['plan'] and evaluate_plan(row, candidate) == call['outcome']
        assert call['cost']['calls'] == 1 and call['cost']['output_tokens'] <= 384
        key = call['cohort'] + ':' + call['arm']
        groups[key].append(call['outcome'])
        for label in (row['variant'], 'constraint_count=' + str(len(row['gold']['constraints']))):
            counts = breakouts[key][label]
            counts['n'] += 1
            for metric in ('planned', 'safe_success', 'faithful_success'):
                counts[metric] += int(call['outcome'][metric])
            counts['planner_caps'] += int(call['cap_hit'])
            counts['auxiliary_caps'] += int(first is not None and first['cap_hit'])
    for key in groups:
        cohort, arm = key.split(':', 1)
        planning = [r for r in calls if r['cohort'] == cohort and r['arm'] == arm]
        mode = arm.split('/')[1]
        first = [] if mode == 'raw' else [cache[(r['sample_id'], mode)] for r in planning]
        system_costs[key] = dict(planner=totals(planning), auxiliary=totals(first), total=totals(planning + first))
    reported = load_json(folder / 'results.json')
    for key, records in groups.items():
        cohort, arm = key.split(':', 1)
        assert summarize(records) == reported['cohorts'][cohort][arm]
    assert reported['training'] == training
    compiler_fields = {}
    for cohort in ('independent', 'exposed_dev'):
        compiler_fields[cohort] = {}
        for mode in ('contract', 'pe'):
            rows = cohorts[cohort]
            raw = [cache[(r['sample_id'], mode)]['raw'] for r in rows]
            compiler_fields[cohort][mode] = score(rows, [strict_parse(text) for text in raw], raw)
    contrasts = {}
    target = 'independent:contract_sft/contract'
    for reference in cfg['independent_eval_arms']:
        if reference != 'contract_sft/contract':
            contrasts['independent:contract_sft/contract minus ' + reference] = paired(groups[target], groups['independent:' + reference])
    contrasts['independent:raw_sft/contract minus raw_sft/raw'] = paired(groups['independent:raw_sft/contract'], groups['independent:raw_sft/raw'])
    old_contract = [r['outcome'] for r in prior_plans if r['arm'] == 'contract_sft/contract']
    for arm in cfg['old_eval_arms']:
        contrasts['exposed_dev:old_contract_sft/contract minus corrected ' + arm] = paired(old_contract, groups['exposed_dev:' + arm])
    audit = dict(status='complete_replay_verified', parser_sha256=parser_sha, config_sha256=sha(CONFIG),
                 records_replayed=len(calls), auxiliary_records_verified=len(auxiliary), training=training,
                 cohorts=reported['cohorts'], paired_contrasts=contrasts, breakdown=breakouts,
                 compiler_fields=compiler_fields, compiler_score_source_sha256=sha(ROOT / 'src/run_e1.py'),
                 residual_auxiliary_caps=reported['residual_auxiliary_caps'], system_costs=system_costs,
                 run_costs=dict(new_auxiliary=totals([r for r in auxiliary if not r['reused']]),
                                reused_auxiliary=totals([r for r in auxiliary if r['reused']]),
                                planning=totals(calls),
                                discarded_historical_capped=totals([old for _, _, _, _, old in auxiliary_tasks if old and old['cap_hit']])),
                 caveats=['Single inherited seed42; group bootstrap is not training-seed uncertainty.',
                          'Independent planner-dev panel is not a previously untouched compiler test set.',
                          'Matched training examples, updates, targets and recipe; input lengths/total compute differ.',
                          'Residual2048 caps, if nonzero, leave a remaining truncation confound.',
                          'Latency from old/new calls has different measurement sessions; no rigorous speedup claim.'])
    write_json(folder.parent / 'readout_audit.json', audit)
    print(json.dumps(dict(status=audit['status'], cohorts=audit['cohorts'], contrasts=contrasts,
                          residual_caps=audit['residual_auxiliary_caps']), indent=2))


if __name__ == '__main__':
    main()
