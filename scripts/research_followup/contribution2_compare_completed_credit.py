"""Derive matched full-run credit comparisons from preserved per-sample records."""
from collections import Counter
import json
from pathlib import Path

from common import paired, read_rows, sha
from contribution2_credit_transitions import state


ROOT = Path(__file__).resolve().parents[2]
RUNS = (
    'contribution2_resource_credit_20261127_v2',
    'contribution2_resource_credit_seed43_20261127_v1',
    'contribution2_component_credit_20261127_v1',
    'contribution2_component_credit_seed43_20261127_v1',
)
ARMS = ('contract_sft', 'sequence', 'counterfactual', 'shifted')


def compare(left, right):
    indexed = {row['sample_id']: row for row in right}
    assert set(indexed) == {row['sample_id'] for row in left}
    transitions = Counter()
    changes = []
    for row in left:
        before = state(indexed[row['sample_id']]['outcome'])
        after = state(row['outcome'])
        transitions[before + ' -> ' + after] += 1
        if before != after:
            changes.append(dict(sample_id=row['sample_id'],
                                group_id=row['outcome']['group_id'],
                                before=before, after=after))
    outcomes = [[row['outcome'] for row in records] for records in (left, right)]
    safe_outcomes = [[dict(row, faithful_success=row['safe_success']) for row in records]
                     for records in outcomes]
    return dict(faithful=paired(*outcomes), safe=paired(*safe_outcomes),
                transitions=dict(transitions), changes=changes)


def main():
    protocols = {name: json.loads((ROOT / 'outputs' / name / 'results/protocol.json').read_text())
                 for name in RUNS}
    panel = read_rows(ROOT / 'outputs/contribution3_dataset_validation_20261126/independent_dev_panel.jsonl')
    resources = {row['sample_id'] for row in panel
                 if any(c['type'] in ('budget', 'deadline') for c in row['gold']['constraints'])}
    trainrows = {row['sample_id']: row for row in read_rows(ROOT / 'data/processed_v6/train.jsonl')}
    full = {name: read_rows(ROOT / 'outputs' / name / 'results/decisions.jsonl') for name in RUNS}

    def subset(records, kind):
        return [row for row in records if row['outcome']['variant'] != 'none'
                and (kind == 'all' or ((row['sample_id'] in resources) == (kind == 'resource')))]

    kinds = ('all', 'resource', 'nonresource')
    result = dict(status='complete', runs={}, cross_run={}, matched_protocol={})
    for name in RUNS:
        base = ROOT / 'outputs' / name
        assert json.loads((base / 'results/completion.json').read_text())['status'] == 'complete'
        audit = json.loads((base / 'readout_audit.json').read_text())
        assert audit['status'] == 'complete_replay_verified'
        receipt = json.loads((base / 'receipt.json').read_text())
        assert all(sha(base / 'results' / file) == digest for file, digest in receipt.items())
        arms = {arm: [r for r in full[name] if r['arm'] == arm] for arm in ARMS}
        entry = dict(decisions_sha256=sha(base / 'results/decisions.jsonl'),
                     protocol_sha256=sha(base / 'results/protocol.json'), counts={}, paired={}, training={})
        result['runs'][name] = entry
        for arm, records in arms.items():
            entry['counts'][arm] = {}
            for kind in kinds:
                selected = subset(records, kind)
                counts = dict(n=len(selected),
                              faithful=sum(r['outcome']['faithful_success'] for r in selected),
                              safe=sum(r['outcome']['safe_success'] for r in selected),
                              invalid=sum(not r['outcome']['planned'] or not r['outcome']['completed']
                                          for r in selected))
                counts['safe_extra'] = counts['safe'] - counts['faithful']
                entry['counts'][arm][kind] = counts
                if kind in ('all', 'resource'):
                    audited = audit['summaries' if kind == 'all' else 'resource_summaries'][arm]
                    assert counts['n'] == audited['constrained_n']
                    assert counts['faithful'] == round(audited['faithful'] * counts['n'])
                    assert counts['safe'] == round(audited['safe'] * counts['n'])
            if arm == 'contract_sft':
                continue
            rolls = read_rows(base / 'results' / arm / 'rollouts.jsonl')
            steps = read_rows(base / 'results' / arm / 'train_steps.jsonl')
            credit = Counter()
            for row in rolls:
                assert arm == 'sequence' or 'credit_applied' in row
                for item in row.get('credit_applied', []):
                    credit[trainrows[row['sample_id']]['gold']['constraints'][item['constraint']]['type']] += 1
            assert len(steps) == 24 and len(rolls) == 384
            assert sum(credit.values()) == audit['credit_audit'][arm].get('localized_constraints', 0)
            boundary = json.loads((base / ('boundary_' + arm + '.json')).read_text())
            assert boundary['source_sha256'] == sha(base / 'results' / arm / 'rollouts.jsonl')
            if arm != 'sequence':
                # This existing diagnostic assumes nonconstant total reward. It must
                # agree with realized routing before using it for a component run.
                assert all(credit[kind] == boundary['counts'].get(kind + '_effective_signal_rollouts', 0)
                           for kind in ('budget', 'deadline'))
            entry['training'][arm] = dict(
                credit_by_type=dict(credit),
                boundary_source_verified=True,
                boundary_signal_matches_actual=(arm != 'sequence'),
                last_five_steps=[{key: step[key] for key in ('step', 'loss', 'grad_norm', 'max_ratio_delta')}
                                 for step in steps[-5:]],
                steps=len(steps), rollouts=len(rolls))
        for control in ('contract_sft', 'sequence', 'shifted'):
            entry['paired'][control] = {
                kind: compare(subset(arms['counterfactual'], kind), subset(arms[control], kind))
                for kind in kinds}
    for other in RUNS[1:]:
        first, second = protocols[RUNS[0]], protocols[other]
        checks = {key: first['training_protocol'][key] == second['training_protocol'][key]
                  for key in first['training_protocol'] if key != 'source_sha256'}
        checks['starting_adapter_hashes'] = first['initial_adapter_sha256'] == second['initial_adapter_sha256']
        checks['fixed_sft_decisions'] = ([r['plan'] for r in full[RUNS[0]] if r['arm'] == 'contract_sft']
                                         == [r['plan'] for r in full[other] if r['arm'] == 'contract_sft'])
        assert all(checks.values()), checks
        result['matched_protocol'][other] = checks
        result['cross_run'][other] = {
            arm: {kind: compare(subset([r for r in full[other] if r['arm'] == arm], kind),
                                subset([r for r in full[RUNS[0]] if r['arm'] == arm], kind))
                  for kind in kinds}
            for arm in ('sequence', 'counterfactual', 'shifted')}
    result['same_seed_normalization'] = {}
    for scalar_name, component_name in ((RUNS[0], RUNS[2]), (RUNS[1], RUNS[3])):
        scalar_cfg = protocols[scalar_name]['config']
        component_cfg = protocols[component_name]['config']
        seed = scalar_cfg['seed']
        assert component_cfg['seed'] == seed
        config_differences = {key: [scalar_cfg.get(key), component_cfg.get(key)]
                              for key in scalar_cfg.keys() | component_cfg.keys()
                              if scalar_cfg.get(key) != component_cfg.get(key)}
        assert set(config_differences) <= {'experiment', 'hypothesis', 'scope', 'advantage_protocol'}
        initial_draws = []
        for name in (scalar_name, component_name):
            initial_draws.append([{key: row[key] for key in ('sample_id', 'draw', 'raw', 'prefix', 'completion', 'reward')}
                                  for row in read_rows(ROOT / 'outputs' / name / 'results/sequence/rollouts.jsonl')
                                  if row['batch'] == 0])
        assert initial_draws[0] == initial_draws[1]
        result['seed' + str(seed) + '_scalar_component_first_batch_identical'] = True
        result['same_seed_normalization'][str(seed)] = dict(
            scalar_run=scalar_name, component_run=component_name, final_update=24,
            configuration_differences=config_differences,
            comparisons={arm: {kind: compare(subset([r for r in full[component_name] if r['arm'] == arm], kind),
                                             subset([r for r in full[scalar_name] if r['arm'] == arm], kind))
                               for kind in kinds} for arm in ('sequence', 'counterfactual', 'shifted')})
    out = ROOT / 'outputs/contribution2_completed_credit_comparison_20261127.json'
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding='utf-8')
    print(json.dumps(dict(output=str(out), counts={name: result['runs'][name]['counts'] for name in RUNS})))


if __name__ == '__main__':
    main()
