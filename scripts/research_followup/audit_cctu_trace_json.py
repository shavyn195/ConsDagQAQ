"""Frozen audit for the finite-JSON coverage control after the failed interface."""
import hashlib
import json
from pathlib import Path
import zipfile
from cctu_order_probe import sha, read_rows
import audit_cctu_trace as parent

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'outputs/cctu_trace_json_control_20261128_v1'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def verify_inputs():
    old_manifest, old_tasks, cases = parent.verify_frozen()
    p = OUTPUT / 'frozen_panel'
    m = read(p / 'manifest.json')
    assert (p / 'panel.jsonl').read_bytes() == (parent.OUTPUT / 'frozen_panel/panel.jsonl').read_bytes()
    assert sha(p / 'panel.jsonl') == m['panel_sha256'] == old_manifest['panel_sha256']
    assert sha(parent.OUTPUT / 'frozen_panel/manifest.json') == m['parent_manifest_sha256']
    assert sha(parent.OUTPUT / 'run_results/calls.jsonl') == m['parent_results_sha256']
    assert sha(parent.OUTPUT / 'comparison_decisions.json') == m['parent_decisions_sha256']
    assert sha(ROOT / 'reports/cctu_trace_json_control_protocol_20261128.md') == m['protocol_sha256']
    for path, digest in m['source_sha256'].items():
        assert sha(ROOT / path) == digest, path
    return m, old_tasks, cases


def main():
    m, tasks, cases = verify_inputs()
    deployment = read(OUTPUT / 'deployment.json')
    registration = read(OUTPUT / 'auditor_registration.json')
    assert not deployment['probe_labels_uploaded'] and deployment['gold_constraints_uploaded_only_in_oracle_arm']
    assert registration['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    assert registration['sources_zip_sha256'] == sha(OUTPUT / 'auditor_sources.zip')
    with zipfile.ZipFile(OUTPUT / 'auditor_sources.zip') as z:
        for path, digest in m['source_sha256'].items():
            assert hashlib.sha256(z.read(path)).hexdigest() == digest
    run = OUTPUT / 'run_results'
    receipt, done, preflight = read(OUTPUT / 'receipt.json'), read(run / 'completion.json'), read(run / 'preflight.json')
    assert set(receipt) == {'calls.jsonl', 'completion.json', 'preflight.json', 'runtime.json'}
    for name, digest in receipt.items():
        assert sha(run / name) == digest
    assert done['status'] == 'complete' and done['calls_sha256'] == sha(run / 'calls.jsonl')
    assert preflight['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    assert preflight['source_sha256'] == m['implementation_sha256']['cctu_trace_json_runner.py']
    reference = read(parent.OUTPUT / 'run_results/preflight.json')
    for key in ['model_sha256', 'loader_sha256', 'decoding', 'active_seconds_cap', 'max_prompt_tokens']:
        assert preflight[key] == reference[key], key
    assert preflight['output_constraint'] == 'all_boolean_vectors_finite_json_trie'
    assert preflight['budgets'] == m['budget']
    for n, info in preflight['grammar'].items():
        assert info['paths'] == 2 ** int(n) and info['max_tokens'] <= 768
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == preflight['calls'] == 176
    assert len({(c['id'], c['arm']) for c in calls}) == 176
    for c, t in zip(calls, tasks):
        assert all(c[k] == v for k, v in t.items())
        assert 0 < c['output_tokens'] <= 768 and c['prompt_tokens'] + 768 <= 16384 and c['seconds'] >= 0
    assert max(c['prompt_tokens'] for c in calls) == preflight['max_prompt_tokens']
    lookup = {(c['id'], c['arm']): c for c in calls}
    old = read(parent.OUTPUT / 'comparison_decisions.json')
    strategies, summaries, comparisons, gates, types = {}, {}, {}, {}, {}
    for parser in ['strict', 'first_json']:
        for arm in ['direct_blocks', 'direct_oracle']:
            rows = []
            for case in cases:
                prediction, error = parent.parse_direct(lookup[case['id'], arm], parser)
                for p in case['probes']:
                    rows.append(dict(id=case['id'], probe_id=p['probe_id'], gold_allowed=p['allowed'],
                                     allowed=False if error else prediction[p['probe_id']], error=error, gold_errors=p['errors']))
            key = parser + '/' + arm
            strategies[key], summaries[key] = rows, parent.summarize(rows)
            comparisons[key + '/constrained_minus_old'] = parent.compare(old[key], rows)
        for arm in ['joint_compile_replay', 'independent_compile_replay']:
            key = parser + '/' + arm
            strategies[key] = old[key]
            summaries[key] = parent.summarize(old[key])
        direct = strategies[parser + '/direct_blocks']
        for arm in ['joint_compile_replay', 'independent_compile_replay', 'direct_oracle']:
            comparisons[parser + '/' + arm] = parent.compare(direct, strategies[parser + '/' + arm])
        comp = comparisons[parser + '/joint_compile_replay']
        gate = m['gates']
        valid = all(summaries[parser + '/' + arm]['valid_cases'] == 88 for arm in ['direct_blocks', 'direct_oracle'])
        gates[parser] = dict(interface_passed=valid, passed=valid and comp['false_allow_delta_pp'] <= -gate['min_false_allow_reduction_pp']
                            and comp['false_reject_delta_pp'] <= gate['max_false_reject_increase_pp'], **comp)
    for key, rows in strategies.items():
        types[key] = {kind: dict(total=sum(kind in r['gold_errors'] for r in rows),
                                false_allow=sum(kind in r['gold_errors'] and r['allowed'] for r in rows))
                      for kind in ['prior_turn', 'parallel', 'max_calls']}
    cost = {arm: dict(calls=88, cap_hits=sum(c['cap_hit'] for c in calls if c['arm'] == arm),
                     **{k: sum(c[k] for c in calls if c['arm'] == arm) for k in ['prompt_tokens', 'output_tokens', 'seconds']})
            for arm in ['direct_blocks', 'direct_oracle']}
    result = dict(status='complete_replay_verified', counts=m['counts'], summaries=summaries, comparisons=comparisons,
                  gates=gates, both_parsers_pass=all(g['passed'] for g in gates.values()), cost=cost, error_types=types,
                  elapsed_seconds=done['elapsed_seconds'], grammar_build_seconds=preflight['grammar_build_seconds'],
                  limitations=['Post-result standard interface control; not new method', 'Exposed official fragment with gold-directed synthetic probes',
                               'Oracle arm has privileged structure; its residual errors may include schema interpretation',
                               'Fixed output key order, spaces, and EOS are constrained along with coverage'])
    (OUTPUT / 'comparison_decisions.json').write_text(json.dumps(strategies, indent=2), encoding='utf8')
    (OUTPUT / 'comparison_audit.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps({k: result[k] for k in ['status', 'counts', 'summaries', 'gates', 'cost']}, indent=2))


if __name__ == '__main__':
    main()
