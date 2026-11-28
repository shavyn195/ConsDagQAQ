"""Pre-result frozen scorer for execution consequences, no GPU or tool execution."""
from collections import Counter
import json
import random
from pathlib import Path
import zipfile

from cctu_order_probe import read_rows, sha
from cctu_temporal_semantics import validate_trace
import audit_cctu_typed as inherited
from cctu_trace_consequences import OUTPUT, PARENT, ROOT, SEMANTIC, make_tasks, reference_errors


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def parse_direct(call, parser):
    try:
        if call['cap_hit']:
            raise ValueError('output_cap')
        value, _ = inherited.parse_object(call['raw'], parser)
        if set(value) != {'allowed'} or not isinstance(value['allowed'], dict):
            raise ValueError('expected only allowed mapping')
        expected = {p['probe_id'] for p in call['probes']}
        if set(value['allowed']) != expected or any(type(x) is not bool for x in value['allowed'].values()):
            raise ValueError('exact probe IDs and boolean values required')
        return value['allowed'], None
    except (ValueError, TypeError, KeyError) as exc:
        return None, str(exc)


def parse_compilation(calls, parser):
    result = {}
    try:
        for call in calls:
            if call['cap_hit']:
                raise ValueError('output_cap')
            value, _ = inherited.parse_object(call['raw'], parser)
            fields = inherited.FIELDS if call['arm'] == 'joint' else (inherited.ARMS[call['arm']],)
            if set(value) != set(fields):
                raise ValueError('wrong compilation fields')
            for field in fields:
                inherited.normalize(field, value[field], call['names'])
                result[field] = value[field]
        if set(result) != set(inherited.FIELDS):
            raise ValueError('incomplete compiler')
        return result, None
    except (ValueError, TypeError, KeyError) as exc:
        return None, str(exc)


def summarize(rows):
    legal = [r for r in rows if r['gold_allowed']]
    illegal = [r for r in rows if not r['gold_allowed']]
    valid = [r for r in rows if r['error'] is None]
    fa = sum(r['allowed'] for r in illegal)
    fr = sum(not r['allowed'] for r in legal)
    cases = {r['id'] for r in rows}
    failed = {r['id'] for r in rows if r['error'] is not None}
    return dict(probes=len(rows), legal=len(legal), illegal=len(illegal), false_allow=fa, false_reject=fr,
                false_allow_rate=fa / len(illegal) if illegal else None,
                false_reject_rate=fr / len(legal) if legal else None,
                correct=sum(r['allowed'] == r['gold_allowed'] for r in rows),
                valid_probes=len(valid), valid_cases=len(cases) - len(failed), invalid_cases=sorted(failed),
                abstained_probes=len(rows) - len(valid),
                valid_only_accuracy=sum(r['allowed'] == r['gold_allowed'] for r in valid) / len(valid) if valid else None)


def compare(a, b):
    """b minus a; clustered percentile intervals, descriptive development data."""
    assert [(r['id'], r['probe_id']) for r in a] == [(r['id'], r['probe_id']) for r in b]
    aa, bb = summarize(a), summarize(b)
    case_ids = sorted({r['id'] for r in a})
    arrays = []
    for case in case_ids:
        x = summarize([r for r in a if r['id'] == case])
        y = summarize([r for r in b if r['id'] == case])
        arrays.append((x['false_allow'], y['false_allow'], x['illegal'], x['false_reject'], y['false_reject'], x['legal']))
    rng = random.Random(42)
    samples_fa, samples_fr = [], []
    for _ in range(2000):
        total = [0] * 6
        for _ in arrays:
            values = arrays[rng.randrange(len(arrays))]
            for j, value in enumerate(values):
                total[j] += value
        if total[2]:
            samples_fa.append((total[1] - total[0]) / total[2])
        if total[5]:
            samples_fr.append((total[4] - total[3]) / total[5])
    def interval(values):
        values = sorted(values)
        return [100 * values[int(.025 * len(values))], 100 * values[min(len(values) - 1, int(.975 * len(values)))]]
    return dict(false_allow_delta_pp=100 * (bb['false_allow_rate'] - aa['false_allow_rate']),
                false_reject_delta_pp=100 * (bb['false_reject_rate'] - aa['false_reject_rate']),
                false_allow_delta_ci95_pp=interval(samples_fa), false_reject_delta_ci95_pp=interval(samples_fr),
                b_correct_a_wrong=sum(y['allowed'] == y['gold_allowed'] and x['allowed'] != x['gold_allowed'] for x, y in zip(a, b)),
                a_correct_b_wrong=sum(x['allowed'] == x['gold_allowed'] and y['allowed'] != y['gold_allowed'] for x, y in zip(a, b)))


def verify_frozen():
    p = OUTPUT / 'frozen_panel'
    m = read(p / 'manifest.json')
    assert sha(p / 'panel.jsonl') == m['panel_sha256']
    assert sha(p / 'probes_with_labels.jsonl') == m['probes_sha256']
    assert sha(PARENT / 'frozen_panel/manifest.json') == m['parent_manifest_sha256']
    assert sha(PARENT / 'run_results/calls.jsonl') == m['parent_results_sha256']
    assert sha(SEMANTIC) == m['semantic_sha256']
    assert sha(ROOT / 'reports/cctu_trace_consequences_protocol_20261128.md') == m['protocol_sha256']
    for path, digest in m['source_sha256'].items():
        assert sha(ROOT / path) == digest, path
    _, old_tasks, gold = inherited.verify_inputs()
    semantic = {r['id']: r for r in read(SEMANTIC)['records']}
    tasks, cases = make_tasks(old_tasks, gold, semantic)
    assert tasks == read_rows(p / 'panel.jsonl')
    assert cases == read_rows(p / 'probes_with_labels.jsonl')
    for case in cases:
        for probe in case['probes']:
            assert probe['errors'] == reference_errors(probe['trace'], gold[case['id']])
            assert probe['allowed'] == (not probe['errors'])
    return m, tasks, cases


def main():
    m, tasks, cases = verify_frozen()
    deployment = read(OUTPUT / 'deployment.json')
    assert deployment['probe_labels_uploaded'] is False
    assert deployment['gold_constraints_uploaded_only_in_oracle_arm'] is True
    registration = read(OUTPUT / 'auditor_registration.json')
    assert registration['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    with zipfile.ZipFile(OUTPUT / 'auditor_sources.zip') as z:
        import hashlib
        for path, digest in m['source_sha256'].items():
            assert hashlib.sha256(z.read(path)).hexdigest() == digest
    run = OUTPUT / 'run_results'
    receipt, done, preflight = read(OUTPUT / 'receipt.json'), read(run / 'completion.json'), read(run / 'preflight.json')
    assert set(receipt) == {'calls.jsonl', 'completion.json', 'preflight.json', 'runtime.json'}
    for name, digest in receipt.items():
        assert sha(run / name) == digest
    assert done['status'] == 'complete' and done['calls_sha256'] == sha(run / 'calls.jsonl')
    assert preflight['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    assert preflight['source_sha256'] == m['implementation_sha256']['cctu_trace_runner.py']
    reference = read(PARENT / 'run_results/preflight.json')
    for field in ['model_sha256', 'loader_sha256', 'decoding', 'active_seconds_cap']:
        assert preflight[field] == reference[field]
    assert preflight['budgets'] == m['budget']
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == preflight['calls'] == 176
    assert len({(c['id'], c['arm']) for c in calls}) == 176
    for call, task in zip(calls, tasks):
        assert all(call[k] == v for k, v in task.items())
        assert 0 < call['output_tokens'] <= call['max_new_tokens'] == 768
        assert call['prompt_tokens'] + 768 <= 16384 and call['seconds'] >= 0
    assert max(c['prompt_tokens'] for c in calls) == preflight['max_prompt_tokens']
    lookup = {(c['id'], c['arm']): c for c in calls}
    old = read_rows(PARENT / 'run_results/calls.jsonl')
    strategies, summaries, comparisons, gates, error_types = {}, {}, {}, {}, {}
    for parser in ['strict', 'first_json']:
        for arm in ['direct_blocks', 'direct_oracle', 'joint_compile_replay', 'independent_compile_replay']:
            rows = []
            for case in cases:
                if arm.startswith('direct_'):
                    predictions, error = parse_direct(lookup[case['id'], arm], parser)
                else:
                    selected = [c for c in old if c['id'] == case['id'] and ((c['arm'] == 'joint') == (arm == 'joint_compile_replay'))]
                    constraints, error = parse_compilation(selected, parser)
                    predictions = None if error else {p['probe_id']: not validate_trace(p['trace'], constraints['edges'], constraints['parallel_groups'], constraints['max_calls'], []) for p in case['probes']}
                for p in case['probes']:
                    rows.append(dict(id=case['id'], probe_id=p['probe_id'], gold_allowed=p['allowed'],
                                     allowed=False if error else predictions[p['probe_id']], error=error, gold_errors=p['errors']))
            k = parser + '/' + arm
            strategies[k], summaries[k] = rows, summarize(rows)
            error_types[k] = {kind: dict(total=sum(kind in r['gold_errors'] for r in rows),
                                        false_allow=sum(kind in r['gold_errors'] and r['allowed'] for r in rows))
                             for kind in ['prior_turn', 'parallel', 'max_calls']}
        direct = strategies[parser + '/direct_blocks']
        for arm in ['joint_compile_replay', 'independent_compile_replay', 'direct_oracle']:
            comparisons[parser + '/' + arm] = compare(direct, strategies[parser + '/' + arm])
        comp = comparisons[parser + '/joint_compile_replay']
        gates[parser] = dict(passed=m['counts']['cases_with_both'] >= m['gates']['min_cases_with_both']
                            and comp['false_allow_delta_pp'] <= -m['gates']['min_false_allow_reduction_pp']
                            and comp['false_reject_delta_pp'] <= m['gates']['max_false_reject_increase_pp'], **comp)
    cost = {}
    for arm in ['direct_blocks', 'direct_oracle', 'joint_compile_replay', 'independent_compile_replay']:
        selected = [c for c in calls if c['arm'] == arm] if arm.startswith('direct_') else [c for c in old if (c['arm'] == 'joint') == (arm == 'joint_compile_replay')]
        cost[arm] = dict(calls=len(selected), reused=not arm.startswith('direct_'), cap_hits=sum(c['cap_hit'] for c in selected),
                         **{f: sum(c[f] for c in selected) for f in ['prompt_tokens', 'output_tokens', 'seconds']})
    result = dict(status='complete_replay_verified', counts=m['counts'], summaries=summaries, comparisons=comparisons,
                  gates=gates, both_parsers_pass=all(g['passed'] for g in gates.values()), error_types=error_types,
                  cost=cost, elapsed_seconds=done['elapsed_seconds'],
                  limitations=['Gold-directed synthetic traces on exposed data', 'Official three-type fragment, not independently human-verified source truth',
                               'Conservative reject-all for invalid outputs; abstention and coverage are separate', 'Oracle arm has privileged structured constraints',
                               'No real tool execution, complete task success, or novelty claim'])
    (OUTPUT / 'comparison_decisions.json').write_text(json.dumps(strategies, indent=2), encoding='utf8')
    (OUTPUT / 'comparison_audit.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps({k: result[k] for k in ['status', 'counts', 'summaries', 'gates', 'cost']}, indent=2))


if __name__ == '__main__':
    main()
