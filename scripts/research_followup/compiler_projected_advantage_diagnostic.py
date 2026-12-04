"""CPU diagnostic for a stratified, order-preserving F/C advantage.

The candidate retains constraint signal inside each functional stratum while
placing a fixed gap between functional failure and success. It is intentionally
diagnostic only: no model or GPU is touched here.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import read_rows, sha  # noqa: E402
from planner_grpo_core import group_advantages  # noqa: E402


def z(values, eps=1e-4):
    return group_advantages(values, eps)


def projected(functional, constraint, alpha=0.25, eps=1e-4):
    """Build a bounded score: F is primary, C is centered within each F stratum."""
    if not all(f in (0.0, 1.0) for f in functional):
        raise ValueError("functional reward must be binary")
    out = [float(f) for f in functional]
    for f in (0.0, 1.0):
        indices = [i for i, value in enumerate(functional) if value == f]
        if len(indices) > 1:
            values = [constraint[i] for i in indices]
            within = z(values, eps)
            # Normalize the within-stratum term so its total span is below one.
            span = max(within) - min(within)
            scale = (alpha / span) if span > eps else 0.0
            for i, value in zip(indices, within):
                out[i] += scale * value
    return z(out, eps)


def sign(v, tol=1e-12):
    return 1 if v > tol else -1 if v < -tol else 0


def pair_stats(group, method, key, same_f=False):
    comparable = concordant = discordant = 0
    for i, a in enumerate(group):
        for b in group[i + 1:]:
            if same_f and a['functional'] != b['functional']:
                continue
            x, y = a[method] - b[method], a[key] - b[key]
            if abs(x) <= 1e-12 or abs(y) <= 1e-12:
                continue
            comparable += 1
            if x * y > 0:
                concordant += 1
            else:
                discordant += 1
    return comparable, concordant, discordant


def order_changes(group, left, right):
    changed = 0
    for i, a in enumerate(group):
        for b in group[i + 1:]:
            changed += sign(a[left] - b[left]) != sign(a[right] - b[right])
    return changed


def priority_violations(group, method):
    return sum(
        sign(a[method] - b[method]) != sign(a['functional'] - b['functional'])
        for i, a in enumerate(group) for b in group[i + 1:]
        if a['functional'] != b['functional'])


def diagnose(path):
    groups = defaultdict(list)
    for row in read_rows(path):
        signal = row['signal']
        groups[row['sample_id']].append({
            'sample_id': row['sample_id'], 'draw': row['draw'],
            'functional': float(signal['functional']),
            'constraint': float(signal['semantic']),
        })
    result = Counter()
    examples = []
    for sample_id, group in sorted(groups.items()):
        fs = [r['functional'] for r in group]
        cs = [r['constraint'] for r in group]
        separate = [0.5 * (a + b) for a, b in zip(z(fs), z(cs))]
        hierarchical = z(fs) if len(set(fs)) > 1 else z(cs)
        candidate = projected(fs, cs)
        for item, s, h, p in zip(group, separate, hierarchical, candidate):
            item.update(separate=s, hierarchical=h, projected=p)
        result['groups'] += 1
        result['functional_variable_groups'] += len(set(fs)) > 1
        result['constraint_variable_groups'] += len(set(cs)) > 1
        result['projected_variable_groups'] += len(set(round(x['projected'], 12) for x in group)) > 1
        result['projected_vs_separate_ordering_changes'] += order_changes(group, 'projected', 'separate')
        result['projected_vs_hierarchical_ordering_changes'] += order_changes(group, 'projected', 'hierarchical')
        result['projected_functional_priority_violations'] += priority_violations(group, 'projected')
        for method in ('separate', 'hierarchical', 'projected'):
            comp, concord, discord = pair_stats(group, method, 'constraint', same_f=True)
            result[f'{method}_within_f_comparable'] += comp
            result[f'{method}_within_f_concordant'] += concord
            result[f'{method}_within_f_discordant'] += discord
        if len(set(fs)) > 1 and len(set(cs)) > 1 and len(set(round(x['projected'], 12) for x in group)) > 1 and len(examples) < 8:
            examples.append({'sample_id': sample_id, 'rows': group})
    return {'source': str(path), 'source_sha256': sha(path), 'rollouts': sum(map(len, groups.values())),
            'counts': dict(result), 'examples': examples}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, default=ROOT / 'outputs/compiler_reward_evidence_20261129_v1')
    parser.add_argument('--out', type=Path, default=ROOT / 'outputs/compiler_reward_evidence_20261129_v1/projected_advantage_diagnostic.json')
    args = parser.parse_args()
    arms = {}
    for family in ('factorial', 'semantic', 'conditional'):
        for path in sorted((args.root / family / 'results').glob('*/rollouts.jsonl')):
            arms[f'{family}/{path.parent.name}'] = diagnose(path)
    gate = all(v['counts'].get('functional_variable_groups', 0) and
               v['counts'].get('projected_functional_priority_violations', 1) == 0 and
               v['counts'].get('projected_vs_separate_ordering_changes', 0) >= 8 and
               v['counts'].get('projected_within_f_comparable', 0) > 0
               for v in arms.values())
    output = {'status': 'PASS', 'method': 'functional-stratified constraint projection',
              'alpha': 0.25, 'arms': arms, 'gpu_followup_gate': gate,
              'gate_rule': 'Every arm must have F variation, zero cross-stratum priority violations, at least 8 projected-vs-separate order changes, and within-F constraint comparisons.'}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps({'status': output['status'], 'arms': len(arms), 'gpu_followup_gate': gate, 'out': str(args.out)}))


if __name__ == '__main__':
    main()
