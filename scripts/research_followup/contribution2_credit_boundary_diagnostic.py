"""Measure counterfactual admissibility and actual credit supply on saved rollouts."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from common import read_rows, sha
from contribution2_coupled_credit import _excess, counterfactual_responsibility
from trust_env import check, execute, plan_change_count


def diagnose(path, train):
    rows = {r['sample_id']: r for r in read_rows(train)}
    rollouts = read_rows(path)
    counts = Counter()
    rejected_types = Counter()
    unique = defaultdict(set)
    examples = []
    groups = defaultdict(list)
    for item in rollouts:
        groups[item['sample_id']].append(item)
    assert all(len(g) == 4 for g in groups.values()), 'Only complete G4 groups are comparable'
    for sid, group in groups.items():
        row = rows[sid]
        cs = row['gold']['constraints']
        group_passes = []
        for item in group:
            if item['plan'] is None:
                group_passes.append([0] * len(cs))
            else:
                violations = set(check(row['task'], item['plan'], cs)['violations'])
                group_passes.append([int(i not in violations) for i in range(len(cs))])
        counts['groups'] += 1
        counts['equal_total_reward_groups'] += len({r['reward'] for r in group}) == 1
        for item in group:
            candidate = item['plan']
            counts['rollouts'] += 1
            if candidate is None:
                counts['invalid_rollouts'] += 1
                continue
            try:
                plan_change_count(row['task'], candidate)
            except (ValueError, TypeError):
                counts['invalid_rollouts'] += 1
                continue
            trace = execute(row['task'], candidate)
            if not trace['valid'] or not trace['completed']:
                counts['incomplete_rollouts'] += 1
                continue
            old_violations = set(check(row['task'], candidate, cs)['violations'])
            support = counterfactual_responsibility(row['task'], candidate, cs)
            for index, c in enumerate(cs):
                if c['type'] not in ('budget', 'deadline') or index not in old_violations:
                    continue
                kind = c['type']
                counts[kind + '_violated'] += 1
                unique[kind + '_violating_samples'].add(sid)
                stage_support = support.get(index, {}).get('stages', [])
                counts[kind + '_supported'] += bool(stage_support)
                counts[kind + '_multistage_supported'] += len(stage_support) >= 2
                pass_values = [r[index] for r in group_passes]
                active = 0 < sum(pass_values) < 4 and len({r['reward'] for r in group}) > 1
                counts[kind + '_supported_but_zero_group_signal'] += bool(stage_support) and not active
                if stage_support and active:
                    unique[kind + '_effective_signal_samples'].add(sid)
                    counts[kind + '_effective_signal_rollouts'] += 1
                affected = False
                for stage in row['task']['stages']:
                    chosen = [role for role in stage['alternatives'] if role in candidate]
                    if len(chosen) != 1:
                        continue
                    original = chosen[0]
                    for alternative in stage['alternatives']:
                        if alternative == original:
                            continue
                        swapped = list(candidate)
                        swapped[swapped.index(original)] = alternative
                        try:
                            plan_change_count(row['task'], swapped)
                        except (ValueError, TypeError):
                            continue
                        new_trace = execute(row['task'], swapped)
                        if not new_trace['valid'] or not new_trace['completed']:
                            continue
                        reduction = _excess(row['task'], candidate, c) - _excess(row['task'], swapped, c)
                        if reduction <= 1e-12:
                            continue
                        counts['resource_improving_alternatives'] += 1
                        introduced = set(check(row['task'], swapped, cs)['violations']) - old_violations
                        if introduced:
                            counts['resource_improvements_rejected_by_preservation'] += 1
                            affected = True
                            unique['preservation_affected_samples'].add(sid)
                            for j in introduced:
                                rejected_types[cs[j]['type']] += 1
                            if len(examples) < 12:
                                examples.append(dict(sample_id=sid, draw=item['draw'], type=kind,
                                    original=original, alternative=alternative, reduction=reduction,
                                    introduces=[cs[j]['type'] for j in sorted(introduced)]))
                counts['preservation_affected_constraint_rollouts'] += affected
    return dict(status='complete', source_sha256=sha(path), source=str(path),
        counts=dict(counts), unique_samples={k: len(v) for k, v in unique.items()},
        rejected_new_violation_types=dict(rejected_types), examples=examples,
        scope='Repeated training rollouts under evolving policies; not independent tasks or held-out evidence.')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--rollouts', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--train', type=Path, default=ROOT / 'data/processed_v6/train.jsonl')
    a = p.parse_args()
    result = diagnose(a.rollouts, a.train)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open('x', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
