"""Independent replay of the paired frozen-weight wording diagnostic."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import evaluate_plan, paired, public_row, read_rows, sha, summarize
from contribution1_wording_challenge import validate_pairs
from contribution1_audit_fair_controls import load_json, totals, write_json
from fixed_planner import summary_messages
from format_recovery import explicit_messages
from run_e1 import chat_messages, score, strict_parse
from audit_planner_learning_readout import original_parser


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--folder', type=Path, default=ROOT / 'outputs/contribution1_wording_diagnostic_20261126/results')
    a = p.parse_args()
    folder = a.folder
    receipt = load_json(folder.parent / 'receipt.json')
    for name, digest in receipt.items():
        assert sha(folder / name) == digest
    deploy = load_json(folder.parent / 'deployment.json')
    with zipfile.ZipFile(folder.parent / 'run_source_bytes.zip') as archive:
        for name, digest in deploy['source_sha256'].items():
            assert hashlib.sha256(archive.read(name)).hexdigest() == digest
        cfg = json.loads(archive.read('configs/contribution1_wording_challenge_20261126.json'))
    done = load_json(folder / 'completion.json')
    assert done['status'] == 'complete'
    for name, key in [('results.json', 'results_sha256'), ('calls.jsonl', 'calls_sha256'), ('first_stage_calls.jsonl', 'auxiliary_sha256')]:
        assert sha(folder / name) == done[key]
    for key in ('challenge', 'manifest'):
        assert sha(ROOT / cfg[key]) == cfg[key + '_sha256']
    rows = read_rows(ROOT / cfg['challenge'])
    manifest = load_json(ROOT / cfg['manifest'])
    source = {r['sample_id']: r for r in read_rows(ROOT / 'data/processed_v6/dev.jsonl')}
    mapping = validate_pairs(rows, manifest['mapping'], source)
    keyed_rows = {r['sample_id']: r for r in rows}
    protocol = load_json(folder / 'protocol.json')
    assert protocol['config'] == cfg and protocol['source_sample_ids'] == mapping
    fair = ROOT / 'outputs/contribution1_fair_controls_20261126/results'
    assert protocol['fair_results_sha256'] == sha(fair / 'results.json')
    assert protocol['fair_calls_sha256'] == sha(fair / 'calls.jsonl')
    prior = [r for r in read_rows(fair / 'calls.jsonl') if r['cohort'] == 'independent'
             and r['sample_id'] in mapping.values() and r['arm'] in cfg['arms']]
    assert len(prior) == 144
    parser, parser_sha = original_parser()
    for call in prior:
        row = source[call['sample_id']]
        plan = parser(call['raw'], public_row(row))
        assert plan == call['plan'] and evaluate_plan(row, plan) == call['outcome']
    auxiliary = read_rows(folder / 'first_stage_calls.jsonl')
    cache = {(r['sample_id'], r['mode']): r for r in auxiliary}
    assert len(cache) == len(auxiliary) == 96
    assert set(cache) == {(r['sample_id'], m) for r in rows for m in ('generic', 'contract')}
    for record in auxiliary:
        public = public_row(keyed_rows[record['sample_id']])
        assert record['messages'] == (summary_messages(public) if record['mode'] == 'generic' else chat_messages(public))
        assert record['cost']['calls'] == 1 and record['cost']['output_tokens'] <= 2048
    calls = read_rows(folder / 'calls.jsonl')
    keyed = {(r['sample_id'], r['arm']): r for r in calls}
    assert len(keyed) == len(calls) == 144
    assert set(keyed) == {(r['sample_id'], arm) for r in rows for arm in cfg['arms']}
    outcomes = defaultdict(list)
    for call in calls:
        row = keyed_rows[call['sample_id']]
        condition = call['arm'].split('/')[1]
        aux = None if condition == 'raw' else cache[(row['sample_id'], condition)]['raw']
        assert call['messages'] == explicit_messages(row, aux)
        assert call['source_sample_id'] == mapping[row['sample_id']]
        plan = parser(call['raw'], public_row(row))
        assert plan == call['plan'] and evaluate_plan(row, plan) == call['outcome']
        assert call['cost']['calls'] == 1 and call['cost']['output_tokens'] <= 384
        outcomes[call['arm']].append(call['outcome'])
    reported = load_json(folder / 'results.json')
    contrast, transitions = {}, {}
    for arm in cfg['arms']:
        old = [r['outcome'] for r in prior if r['arm'] == arm]
        new = [dict(r['outcome'], sample_id=r['source_sample_id']) for r in calls if r['arm'] == arm]
        assert summarize(outcomes[arm]) == reported['rewritten'][arm]
        assert summarize(old) == reported['original_paired_subset'][arm]
        contrast[arm] = paired(new, old)
        assert contrast[arm] == reported['rewritten_minus_original_faithful'][arm]
        old_by_id = {r['sample_id']: r for r in old}
        transitions[arm] = {variant: {
            'n': sum(r['variant'] == variant for r in new),
            'correct_to_wrong': sum(r['variant'] == variant and old_by_id[r['sample_id']]['faithful_success'] and not r['faithful_success'] for r in new),
            'wrong_to_correct': sum(r['variant'] == variant and not old_by_id[r['sample_id']]['faithful_success'] and r['faithful_success'] for r in new),
        } for variant in ('explicit', 'none')}
    costs = {}
    for arm in cfg['arms']:
        mode = arm.split('/')[1]
        planning = [r for r in calls if r['arm'] == arm]
        first = [] if mode == 'raw' else [cache[(r['sample_id'], mode)] for r in planning]
        costs[arm] = dict(planner=totals(planning), auxiliary=totals(first), total=totals(planning + first))
    result = dict(status='complete_replay_verified', rows=48, task_groups=24, auxiliary_records=96, planning_records=144,
                  parser_sha256=parser_sha, original_paired_subset=reported['original_paired_subset'], rewritten=reported['rewritten'],
                  contrasts=contrast, transitions=transitions, system_costs=costs,
                  auxiliary_caps={mode: sum(r['cap_hit'] for r in auxiliary if r['mode'] == mode) for mode in ('generic', 'contract')},
                  scope=cfg['scope'], caveat='E faithful denominator24; N separately24. No I examples. Same seed42 weights; exploratory paired language intervention.')
    prior_auxiliary = {(r['sample_id'], r['mode']): r for r in read_rows(fair / 'first_stage_calls.jsonl')}
    original_rows = [source[mapping[r['sample_id']]] for r in rows]
    original_raw = [prior_auxiliary[(r['sample_id'], 'contract')]['raw'] for r in original_rows]
    new_raw = [cache[(r['sample_id'], 'contract')]['raw'] for r in rows]
    fixed = load_json(ROOT / 'outputs/local_planning_20261126/gpu-fixed-planner/protocol.json')
    assert sha(ROOT / 'src/run_e1.py') in fixed['source_sha256'].values()
    result['compiler_fields'] = {
        'original_paired_subset': score(original_rows, [strict_parse(r) for r in original_raw], original_raw),
        'rewritten': score(rows, [strict_parse(r) for r in new_raw], new_raw),
        'score_source_sha256': sha(ROOT / 'src/run_e1.py'),
    }
    write_json(folder.parent / 'readout_audit.json', result)
    print(json.dumps(result, indent=2))


if __name__ == '__main__': main()
