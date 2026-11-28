"""Frozen pre-result audit; labels are used only after panel generation."""
from collections import Counter
import argparse
import hashlib
import json
from pathlib import Path
import zipfile

from cctu_witness_review import ROOT, OUT, PARENT, ARMS, read_rows, digest, apply_review, legal, with_cap
from audit_cctu_trace import parse_compilation, summarize, compare
from audit_cctu_typed import parse_object, normalize
from cctu_trace_consequences import reference_errors
from prepare_cctu_witness_review import verify_frozen


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def evaluation(manifest):
    for name, value in manifest['evaluation_sha256'].items():
        assert digest(ROOT / name) == value
    labels = {r['id']: r for r in read_rows(PARENT / 'frozen_panel/labels.jsonl')}
    parent_manifest = read(PARENT / 'frozen_panel/manifest.json')
    assert digest(PARENT / 'frozen_panel/labels.jsonl') == parent_manifest['labels_sha256']
    trace_path = ROOT / 'outputs/cctu_trace_consequences_20261128_v1/frozen_panel'
    assert digest(trace_path / 'probes_with_labels.jsonl') == read(trace_path / 'manifest.json')['probes_sha256']
    probes = {r['id']: r['probes'] for r in read_rows(trace_path / 'probes_with_labels.jsonl')}
    for case, rows in probes.items():
        for p in rows:
            assert p['allowed'] == legal(p['trace'], labels[case]) == (not reference_errors(p['trace'], labels[case]))
    return labels, probes


def coverage(manifest, cases):
    labels, _ = evaluation(manifest)
    rows = []
    for case in cases:
        if case['parent'] is None:
            rows.append(dict(id=case['id'], invalid_parent=True))
            continue
        parent, gold = case['parent'], labels[case['id']]
        oracle = parent
        beneficial = harmful = neutral = 0
        for c in case['candidates']:
            before_ok = c['before'] == gold['max_calls'].get(c['tool'])
            after_ok = c['after'] == gold['max_calls'].get(c['tool'])
            beneficial += after_ok and not before_ok
            harmful += before_ok and not after_ok
            neutral += not before_ok and not after_ok
            if after_ok:
                oracle = with_cap(oracle, c['tool'], c['after'])
        rows.append(dict(id=case['id'], invalid_parent=False, candidates=len(case['candidates']),
                         beneficial=beneficial, harmful=harmful, neither_correct=neutral,
                         parent_exact=parent['max_calls'] == gold['max_calls'],
                         oracle_candidate_exact=oracle['max_calls'] == gold['max_calls']))
    result = dict(status='post_freeze_label_coverage_only', panel_sha256=manifest['hashes']['panel.jsonl'],
                  parent_exact=sum(r.get('parent_exact', False) for r in rows),
                  oracle_candidate_exact=sum(r.get('oracle_candidate_exact', False) for r in rows),
                  beneficial=sum(r.get('beneficial', 0) for r in rows), harmful=sum(r.get('harmful', 0) for r in rows),
                  neither_correct=sum(r.get('neither_correct', 0) for r in rows), records=rows,
                  warning='Privileged coverage diagnostic only. Candidate panel was frozen before these label comparisons; never uploaded.')
    (OUT / 'candidate_coverage.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    return result


def transition(before, after):
    assert [r['id'] for r in before] == [r['id'] for r in after]
    return dict(recovered=sum(not a['caps_exact'] and b['caps_exact'] for a, b in zip(before, after)),
                damaged=sum(a['caps_exact'] and not b['caps_exact'] for a, b in zip(before, after)),
                net=sum(b['caps_exact'] - a['caps_exact'] for a, b in zip(before, after)))


def main():
    manifest, cases, tasks = verify_frozen()
    labels, probes = evaluation(manifest)
    deployment = read(OUT / 'deployment.json')
    assert deployment['labels_uploaded'] is False and deployment['gold_probes_uploaded'] is False
    registration = read(OUT / 'auditor_registration.json')
    assert registration['manifest_sha256'] == digest(OUT / 'frozen_panel/manifest.json')
    assert registration['sources_zip_sha256'] == digest(OUT / 'auditor_sources.zip')
    with zipfile.ZipFile(OUT / 'auditor_sources.zip') as z:
        for name, value in manifest['source_sha256'].items():
            assert hashlib.sha256(z.read(name)).hexdigest() == value
        assert hashlib.sha256(z.read('reports/cctu_witness_review_protocol_20261128.md')).hexdigest() == manifest['protocol_sha256']
    run = OUT / 'run_results'
    receipt = read(OUT / 'receipt.json')
    assert set(receipt) == {'calls.jsonl', 'completion.json', 'preflight.json', 'runtime.json'}
    for name, value in receipt.items():
        assert digest(run / name) == value
    done, flight = read(run / 'completion.json'), read(run / 'preflight.json')
    assert done['status'] == 'complete' and done['calls_sha256'] == digest(run / 'calls.jsonl')
    reference = read(PARENT / 'run_results/preflight.json')
    for field in ['model_sha256', 'loader_sha256', 'decoding']:
        assert flight[field] == reference[field], field
    assert flight['active_seconds_cap'] == manifest['budget']['active_seconds_cap'] == 3600
    assert flight['manifest_sha256'] == digest(OUT / 'frozen_panel/manifest.json')
    assert flight['source_sha256'] == manifest['implementation_sha256']['cctu_witness_runner.py']
    assert flight['budgets'] == manifest['budget']
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == flight['calls']
    assert len({(c['id'], c['arm']) for c in calls}) == len(calls)
    for i, (call, task) in enumerate(zip(calls, tasks)):
        assert all(call[k] == v for k, v in task.items())
        assert call['prompt_tokens'] == flight['prompt_lengths'][i]
        assert 0 < call['output_tokens'] <= 768 and call['prompt_tokens'] + 768 <= 16384
    lookup = {(c['id'], c['arm']): c for c in calls}
    old = {c['id']: c for c in read_rows(PARENT / 'run_results/calls.jsonl') if c['arm'] == 'joint'}
    full = {}
    for parser in ['strict', 'first_json']:
        case_rows, probe_rows, summaries = {}, {}, {}
        for arm in ['parent'] + ARMS:
            cases_out, probes_out = [], []
            for case in cases:
                case_id = case['id']
                parent, error = parse_compilation([old[case_id]], parser)
                call = lookup.get((case_id, arm))
                if arm == 'parent':
                    result, review = parent, dict(status='parent', accepted=[])
                else:
                    result, review = apply_review(parent, case, call, parser)
                exact = result is not None and result['max_calls'] == labels[case_id]['max_calls']
                accepted_beneficial = accepted_harmful = accepted_neither = 0
                for key in review['accepted']:
                    c = next(c for c in case['candidates'] if c['candidate_id'] == key)
                    target = labels[case_id]['max_calls'].get(c['tool'])
                    accepted_beneficial += c['after'] == target and c['before'] != target
                    accepted_harmful += c['before'] == target and c['after'] != target
                    accepted_neither += c['before'] != target and c['after'] != target
                cases_out.append(dict(id=case_id, caps_exact=exact, review=review,
                    parent_error=error, caps=None if result is None else result['max_calls'],
                    accepted_beneficial=accepted_beneficial, accepted_harmful=accepted_harmful,
                    accepted_neither=accepted_neither))
                for probe in probes[case_id]:
                    allowed = False if result is None else legal(probe['trace'], result)
                    if result is not None:
                        assert allowed == (not reference_errors(probe['trace'], result))
                    probes_out.append(dict(id=case_id, probe_id=probe['probe_id'], gold_allowed=probe['allowed'],
                                          allowed=allowed, error=error if result is None else None))
            case_rows[arm], probe_rows[arm] = cases_out, probes_out
            summaries[arm] = dict(caps_exact=sum(r['caps_exact'] for r in cases_out), cases=len(cases_out),
                                 review_status=dict(Counter(r['review']['status'] for r in cases_out)),
                                 accepted_beneficial=sum(r['accepted_beneficial'] for r in cases_out),
                                 accepted_harmful=sum(r['accepted_harmful'] for r in cases_out),
                                 accepted_neither=sum(r['accepted_neither'] for r in cases_out),
                                 execution=summarize(probes_out))
        comparisons = {arm: dict(caps_transition=transition(case_rows['parent'], case_rows[arm]),
                                 execution=compare(probe_rows['parent'], probe_rows[arm])) for arm in ARMS}
        pair = dict(caps_transition=transition(case_rows['pair_review'], case_rows['witness_review']),
                    execution=compare(probe_rows['pair_review'], probe_rows['witness_review']))
        w = summaries['witness_review']
        trans = comparisons['witness_review']['caps_transition']
        execution = comparisons['witness_review']['execution']
        gate = dict(gain_over_pair=pair['caps_transition']['net'] >= 3,
                    gain_over_parent=trans['net'] >= 3, parent_damage=trans['damaged'] <= 2,
                    no_worse_fresh=w['caps_exact'] >= summaries['fresh_caps']['caps_exact'],
                    no_worse_source=w['caps_exact'] >= summaries['source_review']['caps_exact'],
                    false_allow=execution['false_allow_delta_pp'] <= 0,
                    false_reject=execution['false_reject_delta_pp'] <= 2)
        clean = {arm: dict(caps_exact=sum(r['caps_exact'] for r in case_rows[arm] if r['id'] not in manifest['source_disputed_ids']),
                          cases=sum(r['id'] not in manifest['source_disputed_ids'] for r in case_rows[arm]),
                          execution=summarize([r for r in probe_rows[arm] if r['id'] not in manifest['source_disputed_ids']])) for arm in summaries}
        full[parser] = dict(summaries=summaries, comparisons_to_parent=comparisons, witness_vs_pair=pair,
                            gates=gate, all_gates_pass=all(gate.values()), source_dispute_excluded=clean,
                            case_rows=case_rows, probe_rows=probe_rows)
    # Preserve a numeric regression check against the previously audited baseline.
    assert full['strict']['summaries']['parent']['execution']['correct'] == 772
    assert full['first_json']['summaries']['parent']['execution']['correct'] == 810
    costs = {arm: dict(calls=sum(c['arm'] == arm for c in calls),
                       prompt_tokens=sum(c['prompt_tokens'] for c in calls if c['arm'] == arm),
                       output_tokens=sum(c['output_tokens'] for c in calls if c['arm'] == arm),
                       seconds=sum(c['seconds'] for c in calls if c['arm'] == arm),
                       cap_hits=sum(c['cap_hit'] for c in calls if c['arm'] == arm)) for arm in ARMS}
    report = dict(status='complete_replay_verified', calls=len(calls), costs=costs,
                  run_seconds=done['elapsed_seconds'], cpu_feasibility=read(OUT / 'cpu_feasibility.json'),
                  candidate_coverage=coverage(manifest, cases), parsers=full,
                  overall_gate=all(r['all_gates_pass'] for r in full.values()),
                  source_manifest_sha256=digest(OUT / 'frozen_panel/manifest.json'))
    (OUT / 'comparison_audit.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    compact = dict(status=report['status'], calls=report['calls'], costs=costs, overall_gate=report['overall_gate'],
                   parsers={p: {k: r[k] for k in ['summaries', 'comparisons_to_parent', 'witness_vs_pair', 'gates', 'all_gates_pass', 'source_dispute_excluded']} for p, r in full.items()})
    (OUT / 'readout_summary.json').write_text(json.dumps(compact, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(dict(status=report['status'], calls=len(calls), overall_gate=report['overall_gate'],
          results={p: {a: dict(caps=s['caps_exact'], correct=s['execution']['correct'], fa=s['execution']['false_allow'], fr=s['execution']['false_reject']) for a, s in r['summaries'].items()} for p, r in full.items()}), ensure_ascii=False))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--coverage-only', action='store_true')
    a = p.parse_args()
    if a.coverage_only:
        manifest, cases, _ = verify_frozen()
        result = coverage(manifest, cases)
        print(json.dumps({k: v for k, v in result.items() if k != 'records'}))
    else:
        main()
