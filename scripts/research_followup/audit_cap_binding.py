"""Pre-run scorer: conditional caps, preserved parent fields, independent trace checks."""
from collections import defaultdict
import json
from pathlib import Path
import numpy as np
from cap_binding_data import ROOT, OUT, PARENT, CHOICES, read_rows, sha
from audit_cctu_trace import parse_compilation, summarize
from cctu_temporal_semantics import validate_trace
from cctu_trace_consequences import reference_errors

DISPUTED = {'47', '114', '168', '178', '179', '183', '189', '186'}


def read(path):
    return json.loads(Path(path).read_text(encoding='utf8'))


def caps_from(rows):
    assert len({r['target'] for r in rows}) == len(rows)
    assert all(r['prediction'] in CHOICES for r in rows)
    return {r['target']: int(r['prediction']) for r in rows if r['prediction'] != 'N'}


def controlled_summary(rows, labels):
    bygroup = defaultdict(list)
    for r in rows:
        bygroup[labels[r['id']]['group']].append(r)
    result = dict(queries=len(rows), correct=sum(r['prediction'] == labels[r['id']]['label'] for r in rows),
        groups=len(bygroup), exact_groups=0, changed_pairs=0, changed_both_correct=0,
        stable_pairs=0, stable_both_correct=0, stable_prediction_equal=0)
    for group in bygroup.values():
        assert len(group) == 6
        result['exact_groups'] += all(r['prediction'] == labels[r['id']]['label'] for r in group)
        bytarget = defaultdict(list)
        for r in group:
            bytarget[r['target']].append(r)
        for a, b in bytarget.values():
            la, lb = labels[a['id']]['label'], labels[b['id']]['label']
            kind = 'stable' if la == lb else 'changed'
            result[kind + '_pairs'] += 1
            result[kind + '_both_correct'] += a['prediction'] == la and b['prediction'] == lb
            if kind == 'stable':
                result['stable_prediction_equal'] += a['prediction'] == b['prediction']
    return result


def paired(a, b):
    """Task-bootstrap for whole-compiler exact; descriptive exposed-data interval."""
    assert list(a) == list(b)
    delta = np.asarray([int(b[k]) - int(a[k]) for k in a])
    rng = np.random.default_rng(20261129)
    boot = delta[rng.integers(0, len(delta), (10000, len(delta)))].mean(axis=1) * 100
    return dict(recovered=int((delta == 1).sum()), damaged=int((delta == -1).sum()), net=int(delta.sum()),
        delta_pp=float(delta.mean() * 100), ci95_pp=np.quantile(boot, [.025, .975]).tolist())


def main():
    manifest = read(OUT / 'panel/manifest.json')
    for name, digest in manifest['source_sha256'].items():
        assert sha(Path(__file__).with_name(name)) == digest, name
    for name, digest in manifest['inherited_sha256'].items():
        assert sha(ROOT / name) == digest, name
    for name, digest in manifest['evaluation_sha256'].items():
        assert sha(ROOT / name) == digest, name
    assert sha(ROOT / 'reports/cap_binding_training_protocol_20261129.md') == manifest['protocol_sha256']
    assert sha(ROOT / 'configs/cap_binding_training_20261129.json') == manifest['config_sha256']
    for name, digest in manifest['hashes'].items():
        assert sha(OUT / 'panel' / name) == digest
    run = OUT / 'run_results'
    receipt = read(OUT / 'receipt.json')
    for name, digest in receipt.items():
        assert sha(run / name) == digest
    deployment = read(OUT / 'deployment.json')
    assert deployment['evaluation_labels_uploaded'] is False
    assert sha(OUT / 'registered_sources.zip') == deployment['source_archive_sha256']
    assert read(run / 'completion.json')['status'] == 'complete'
    assert read(run / 'preflight.json')['manifest_sha256'] == sha(OUT / 'panel/manifest.json')
    assert read(run / 'preflight.json') == read(OUT / 'preflight.json')
    old = {r['id']: r for r in read_rows(PARENT / 'run_results/calls.jsonl') if r['arm'] == 'joint'}
    gold = {r['id']: r for r in read_rows(PARENT / 'frozen_panel/labels.jsonl')}
    probe_source = read_rows(ROOT / 'outputs/cctu_trace_consequences_20261128_v1/frozen_panel/probes_with_labels.jsonl')
    probes = {r['id']: r['probes'] for r in probe_source}
    controlled = {r['id']: r for r in read_rows(OUT / 'controlled_labels.jsonl')}
    tasks = read_rows(OUT / 'panel/eval.jsonl')
    arms = ['zero', 'ce', 'change', 'consistent']
    predictions, extracted, controlled_scores, costs = {}, {}, {}, {}
    budgets = []
    for arm in arms:
        rows = read_rows(run / arm / 'predictions.jsonl')
        assert len(rows) == len(tasks)
        assert sha(run / arm / 'predictions.jsonl') == read(run / arm / 'evaluation.json')['predictions_sha256']
        assert read(run / arm / 'complete.json')['status'] == 'complete'
        for r, task in zip(rows, tasks, strict=True):
            assert all(r[k] == task[k] for k in ['id', 'group', 'split', 'target'])
            assert r['arm'] == arm and len(r['logits']) == len(CHOICES)
            assert all(np.isfinite(r['logits']))
            assert r['prediction'] == CHOICES[max(range(len(CHOICES)), key=r['logits'].__getitem__)]
        predictions[arm] = rows
        controlled_scores[arm] = controlled_summary([r for r in rows if r['split'] == 'test'], controlled)
        grouped = defaultdict(list)
        for r in rows:
            if r['split'] == 'cctu_exposed':
                grouped[r['group']].append(r)
        extracted[arm] = {k: caps_from(v) for k, v in grouped.items()}
        assert set(extracted[arm]) == set(gold)
        costs[arm] = dict(eval=read(run / arm / 'evaluation.json'),
            input_tokens=sum(r['input_tokens'] for r in rows),
            natural_input_tokens=sum(r['input_tokens'] for r in rows if r['split'] == 'cctu_exposed'))
        if arm != 'zero':
            training = read(run / arm / 'training.json')
            assert training['status'] == 'complete' and training['steps'] == 36 and training['examples'] == 432
            steps = read_rows(run / arm / 'train_steps.jsonl')
            budgets.append((training['input_tokens'], [r['rows'] for r in steps]))
            costs[arm]['train'] = training
    assert budgets[0] == budgets[1] == budgets[2]
    result = dict(status='complete_replay_verified', manifest_sha256=sha(OUT / 'panel/manifest.json'),
        controlled=controlled_scores, costs=costs, natural={}, gates={}, exposure='88 previously exposed cases')
    for parser in ['strict', 'first_json']:
        summaries, exacts, details = {}, {}, {}
        for arm in ['parent'] + arms:
            exacts[arm], probe_rows, details[arm] = {}, [], []
            for case in gold:
                parent, error = parse_compilation([old[case]], parser)
                comp = parent if arm == 'parent' or parent is None else {**parent, 'max_calls': extracted[arm][case]}
                exacts[arm][case] = comp is not None and comp['max_calls'] == gold[case]['max_calls']
                for probe in probes[case]:
                    expected = not reference_errors(probe['trace'], gold[case])
                    assert expected == probe['allowed']
                    allowed = False if comp is None else not reference_errors(probe['trace'], comp)
                    if comp is not None:
                        assert allowed == (not validate_trace(probe['trace'], comp['edges'], comp['parallel_groups'], comp['max_calls'], []))
                    probe_rows.append(dict(id=case, probe_id=probe['probe_id'], allowed=allowed,
                        gold_allowed=expected, error=error))
                details[arm].append(dict(id=case, exact=exacts[arm][case], compilation=comp, error=error))
            summaries[arm] = dict(caps_exact=sum(exacts[arm].values()), cases=88,
                source_sensitivity_exact=sum(v for k, v in exacts[arm].items() if k not in DISPUTED), source_sensitivity_n=80,
                execution=summarize(probe_rows),
                standalone_caps_exact=None if arm == 'parent' else sum(extracted[arm][k] == v['max_calls'] for k, v in gold.items()))
        comparisons = {a: {b: paired(exacts[b], exacts[a]) for b in ['parent', 'ce', 'change'] if a != b} for a in arms}
        c, p = summaries['consistent'], summaries['parent']
        flags = dict(gain_ce=comparisons['consistent']['ce']['net'] >= 3,
            gain_parent=comparisons['consistent']['parent']['net'] >= 3,
            preserve_parent=comparisons['consistent']['parent']['damaged'] <= 2,
            no_more_false_allow=c['execution']['false_allow'] <= p['execution']['false_allow'],
            false_reject_cap=c['execution']['false_reject_rate'] - p['execution']['false_reject_rate'] <= .02,
            controlled_no_loss=controlled_scores['consistent']['exact_groups'] >= controlled_scores['ce']['exact_groups'],
            invariant_ablation=comparisons['consistent']['change']['net'] >= 1 or
                controlled_scores['consistent']['exact_groups'] >= controlled_scores['change']['exact_groups'] + 2)
        result['gates'][parser] = dict(passed=all(flags.values()), **flags)
        result['natural'][parser] = dict(summaries=summaries, comparisons=comparisons, records=details)
    (OUT / 'audit.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps(dict(controlled=controlled_scores, natural={p: v['summaries'] for p, v in result['natural'].items()},
        gates=result['gates']), indent=2))


if __name__ == '__main__':
    main()
