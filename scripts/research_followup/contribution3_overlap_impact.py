"""Describe exact-tail reuse without filtering data or rerunning any model."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/contribution3_dataset_validation_20261126/overlap_impact.json'


def read(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def tail(row):
    return row['query'].removeprefix(row['task_goal']).strip()


def counts(rows, train_tails):
    result = {}
    for variant in ('explicit', 'implicit', 'none'):
        selected = [r for r in rows if r['variant'] == variant]
        result[variant] = dict(n=len(selected), exact_tail_reused=sum(tail(r) in train_tails for r in selected))
    result['all'] = dict(n=len(rows), exact_tail_reused=sum(tail(r) in train_tails for r in rows))
    return result


def main():
    data = ROOT / 'data/processed_v6'
    train = read(data / 'train.jsonl')
    tails = {tail(r) for r in train}
    dev = read(data / 'dev.jsonl')
    by_id = {r['sample_id']: r for r in dev}
    plan_file = ROOT / 'outputs/matched_planner_sft_inputs_20261126/results/decisions.jsonl'
    plans = read(plan_file)
    ids = {r['sample_id'] for r in plans}
    independent = read(ROOT / 'outputs/contribution3_dataset_validation_20261126/independent_dev_panel.jsonl')
    split_counts = {name: counts(read(data / (name + '.jsonl')), tails)
                    for name in ('dev', 'test_tpl_ho', 'test_tool_ho', 'test_struct_ho', 'test_composition_ho')}
    # Reconcile with the already archived all-data audit; never edit that artifact.
    original = json.loads((OUT.parent / 'extended_dataset_audit.json').read_text(encoding='utf-8'))
    for name, result in split_counts.items():
        assert result['all']['exact_tail_reused'] == original['overlaps']['query_without_goal'][name]['rows_with_train_overlap']
    partition = defaultdict(Counter)
    for record in plans:
        row = by_id[record['sample_id']]
        overlap = 'exact_tail_reused' if tail(row) in tails else 'no_exact_tail_reuse'
        category = 'N' if row['variant'] == 'none' else 'EI'
        c = partition[record['arm'] + '/' + category + '/' + overlap]
        c['n'] += 1
        for metric in ('planned', 'safe_success', 'faithful_success'):
            c[metric] += int(record['outcome'][metric])
    result = dict(
        scope='Post-hoc descriptive partition; no exact tail reuse does not mean unseen template or leakage-free.',
        source_sha256={str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in [data / 'train.jsonl', data / 'dev.jsonl', plan_file]},
        split_counts=split_counts,
        old_planner_144=counts([by_id[sid] for sid in sorted(ids)], tails),
        independent_planner_72=counts(independent, tails),
        old_planner_outcomes=dict(partition),
        changes='No data, predictions, scoring, thresholds, training, or live experiment protocol changed.',
    )
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
