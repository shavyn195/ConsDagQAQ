"""Declared supplementary CPU replay, separate from frozen primary gates.

All 11 field-replacement combinations and all seven oracle replacements are
reported. No result-driven selection, source-label edits, or GPU calls.
"""
from itertools import combinations, product
import json
import time
from pathlib import Path
from cctu_binding_matrix import ROOT, OUT, digest, read_rows, controlled_cases
from audit_cctu_binding_matrix import verify_inputs, allows
from audit_cctu_trace import parse_compilation, summarize, compare
from cctu_trace_consequences import reference_errors
from cctu_temporal_semantics import validate_trace


def read(p): return json.loads(p.read_text(encoding='utf8'))


def validate_controlled_truth():
    checked = 0
    for row in controlled_cases():
        names = row['names']; domain = row['domain']; family = row['family']
        # Independent analytical expectations follow the explicitly written clauses.
        n, bound = map(int, row['id'].split('_')[2:4])
        if domain == 'caps':
            batches = [[x] * count for x in names for count in range(1, 5)]
            batches += [[x for x, count in zip(names, counts) for _ in range(count)] for counts in product(range(3), repeat=min(n, 4))]
            subset = {names[0], names[-1]}
            for batch in batches:
                expected = all(batch.count(x) <= bound for x in names if family == 'all' or family == 'only' and x in subset or family == 'except' and x not in subset)
                assert allows(batch, row['gold'], domain) == expected, row['id']
                checked += 1
        else:
            for counts in product(range(5), repeat=n):
                batch = [x for x, count in zip(names, counts) for _ in range(count)]
                if family == 'at_least': expected = not batch or sum(c > 0 for c in counts) >= bound
                elif family == 'all': expected = not batch or all(c > 0 for c in counts)
                elif family == 'repeated': expected = not (counts[0] or counts[1]) or counts[0] >= bound and counts[1] >= 1
                else: expected = True
                assert allows(batch, row['gold'], domain) == expected, row['id']
                checked += 1
    return dict(cases=40, analytical_predicate_checks=checked, passed=True)


def evaluate(cases, compilations):
    rows = []
    for case in cases:
        constraints, error = compilations[case['id']]
        for p in case['probes']:
            allowed = False
            if error is None:
                errs = validate_trace(p['trace'], constraints['edges'], constraints['parallel_groups'], constraints['max_calls'], [])
                assert sorted({e[2] for e in errs}) == reference_errors(p['trace'], constraints)
                allowed = not errs
            rows.append(dict(id=case['id'], probe_id=p['probe_id'], gold_allowed=p['allowed'], allowed=allowed, error=error, gold_errors=p['errors']))
    return rows


def main():
    verify_inputs()
    assert read(OUT / 'comparison_audit.json')['status'] == 'complete_replay_verified'
    tick = time.perf_counter()
    controlled = validate_controlled_truth()
    olddir = ROOT / 'outputs/cctu_typed_extraction_20261128_v1'
    tracedir = ROOT / 'outputs/cctu_trace_consequences_20261128_v1'
    tm = read(tracedir / 'frozen_panel/manifest.json')
    assert digest(tracedir / 'frozen_panel/probes_with_labels.jsonl') == tm['probes_sha256']
    assert digest(olddir / 'run_results/calls.jsonl') == tm['parent_results_sha256']
    cases = read_rows(tracedir / 'frozen_panel/probes_with_labels.jsonl')
    oldcalls = {c['id']: c for c in read_rows(olddir / 'run_results/calls.jsonl') if c['arm'] == 'joint'}
    gold = {r['id']: r for r in read_rows(OUT / 'frozen_panel/official_labels.jsonl')}
    new = read(OUT / 'comparison_decisions.json')
    newcalls = read_rows(OUT / 'run_results/calls.jsonl')
    summaries = {}; comparisons = {}; strategies = {}; costs = {}
    configs = [(None, None)] + [(a, None) for a in ['caps_sparse', 'caps_dense', 'caps_rules']] + [(None, a) for a in ['parallel_flat', 'parallel_rules']]
    configs += list(product(['caps_sparse', 'caps_dense', 'caps_rules'], ['parallel_flat', 'parallel_rules']))
    for parser in ['strict', 'first_json']:
        parent = {i: parse_compilation([call], parser) for i, call in oldcalls.items()}
        lookup = {(r['id'], r['arm']): r for r in new[parser] if r['cohort'] == 'natural'}
        for caparm, pararm in configs:
            label = '+'.join(x for x in (caparm, pararm) if x) or 'old_joint'
            compiled = {}
            for i in oldcalls:
                c, error = parent[i]
                c = dict(c) if c is not None else None
                # Preserve the original whole-compilation validity boundary: no salvage from malformed old JSON.
                if error is None:
                    for arm, field in [(caparm, 'max_calls'), (pararm, 'parallel_groups')]:
                        if arm is None: continue
                        r = lookup[i, arm]
                        if not r['valid']: error = f'{arm}: {r["error"]}'
                        else: c[field] = r['prediction']
                compiled[i] = (c, error)
            key = parser + '/' + label
            strategies[key] = evaluate(cases, compiled); summaries[key] = summarize(strategies[key])
            if label != 'old_joint': comparisons[key] = compare(strategies[parser + '/old_joint'], strategies[key])
            if parser == 'strict':
                additional = [c for c in newcalls if c['cohort'] == 'natural' and c['arm'] in (caparm, pararm)]
                costs[label] = dict(additional_calls=len(additional), **{k: sum(c[k] for c in additional) for k in ['prompt_tokens', 'output_tokens', 'seconds']})
        # Privileged-label counterfactual: only valid parent compilations are repaired.
        fields = ['edges', 'parallel_groups', 'max_calls']
        for count in range(1, 4):
            for selected in combinations(fields, count):
                label = 'oracle_' + '+'.join(selected); compiled = {}
                for i, (c, error) in parent.items():
                    d = dict(c) if c is not None else None
                    if error is None:
                        for field in selected: d[field] = gold[i][field]
                    compiled[i] = (d, error)
                key = parser + '/' + label
                strategies[key] = evaluate(cases, compiled); summaries[key] = summarize(strategies[key])
    # Parent output must reproduce the already frozen old execution scores exactly.
    expected = read(tracedir / 'comparison_audit.json')['summaries']
    for p in ['strict', 'first_json']:
        assert summaries[p + '/old_joint'] == expected[p + '/joint_compile_replay']
    result = dict(status='supplementary_replay_verified', controlled_truth=controlled, summaries=summaries,
                  comparisons=comparisons, additional_cost=costs, cpu_seconds=time.perf_counter()-tick,
                  hashes={name: digest(path) for name,path in [('script',Path(__file__)), ('new_decisions',OUT/'comparison_decisions.json'), ('old_calls',olddir/'run_results/calls.jsonl'), ('probes',tracedir/'frozen_panel/probes_with_labels.jsonl')]},
                  limitations=['All 11 combinations, no selected winner; extra calls and full source make these unequal-cost add-ons.',
                               'Oracle repairs use labels, are not deployable, and do not repair invalid parent compilations.',
                               'Same 946 exposed gold-directed fragment probes, not complete task success.',
                               'Supplementary development analysis does not change the frozen primary gates.'])
    (OUT / 'supplementary_replay.json').write_text(json.dumps(result, indent=2),encoding='utf8')
    (OUT / 'supplementary_decisions.json').write_text(json.dumps(strategies, indent=2),encoding='utf8')
    print(json.dumps(dict(status=result['status'], controlled_truth=controlled, summaries={k:{n:v[n] for n in ['false_allow','false_reject','correct','valid_cases']} for k,v in summaries.items()}), indent=2))


if __name__ == '__main__': main()
