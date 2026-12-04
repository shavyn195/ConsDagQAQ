"""Full replay of the source-coverage control, retaining the original labels."""
import hashlib
import json
from pathlib import Path
import zipfile
import audit_cctu_typed as parent
from audit_cctu_focus import paired
from cctu_scope_routing import scope_tasks, routed_blocks, SCOPE_RULE, OUTPUT
from cctu_order_probe import sha, read_rows


def verify_inputs():
    pm, old_tasks, labels = parent.verify_inputs()
    p = OUTPUT / 'frozen_panel'
    m, deployment = parent.read(p / 'manifest.json'), parent.read(OUTPUT / 'deployment.json')
    assert m['parent_manifest_sha256'] == sha(parent.OUTPUT / 'frozen_panel/manifest.json')
    assert m['parent_results_sha256'] == sha(parent.OUTPUT / 'run_results/calls.jsonl')
    for name in ['panel', 'source_panel', 'labels']:
        assert sha(p / (name + '.jsonl')) == m[name + '_sha256']
    for name in ['source_panel', 'labels']:
        assert (p / (name + '.jsonl')).read_bytes() == (parent.OUTPUT / 'frozen_panel' / (name + '.jsonl')).read_bytes()
    source = read_rows(p / 'source_panel.jsonl')
    tasks = read_rows(p / 'panel.jsonl')
    assert tasks == scope_tasks(old_tasks, source) and len(tasks) == 88
    old = {t['id']: t for t in old_tasks if t['arm'] == 'joint'}
    originals = {r['id']: r for r in source}
    for t in tasks:
        assert t['messages'][0]['role'] == old[t['id']]['messages'][0]['role']
        assert t['messages'][0]['content'] == old[t['id']]['messages'][0]['content'] + ' ' + SCOPE_RULE
        assert t['max_new_tokens'] == old[t['id']]['max_new_tokens'] == 768
        assert t['names'] == old[t['id']]['names'] and t['arm'] == 'joint'
        material, catalog = t['messages'][1]['content'].split('\nTool catalog:\n')
        assert t['selected_blocks'] == routed_blocks(originals[t['id']])
        assert json.loads(material.removeprefix('Quoted task material:\n')) == '\n\n'.join(b['text'] for b in t['selected_blocks'])
        for b in t['selected_blocks']:
            lines = originals[t['id']]['messages'][b['message_index']]['content'].splitlines()
            assert b['text'] == '\n'.join(lines[b['start_line']:b['end_line_exclusive']])
        assert json.loads(catalog) == originals[t['id']]['tools']
    assert sha(Path(__file__).with_name('cctu_scope_routing.py')) == m['task_factory_sha256']
    assert sha(parent.ROOT / 'reports/cctu_scope_routing_protocol_20261128.md') == m['protocol_sha256']
    assert Path(__file__).with_name('cctu_scope_runner.py').read_text() == Path(__file__).with_name('cctu_typed_runner.py').read_text().replace('len(tasks)==352', 'len(tasks)==88')
    assert Path(__file__).with_name('cctu_scope_waiter.py').read_text() == Path(__file__).with_name('cctu_typed_waiter.py').read_text().replace('cctu_typed_runner.py', 'cctu_scope_runner.py')
    with zipfile.ZipFile(OUTPUT / 'deployed_sources.zip') as z:
        for name, digest in deployment['files'].items():
            assert hashlib.sha256(z.read(name)).hexdigest() == digest
        assert hashlib.sha256(z.read('scripts/research_followup/cctu_scope_routing.py')).hexdigest() == m['task_factory_sha256']
        assert hashlib.sha256(z.read('scripts/research_followup/cctu_typed_extraction.py')).hexdigest() == pm['task_factory_sha256']
    for name, digest in m['implementation_sha256'].items():
        assert deployment['files']['scripts/research_followup/' + name] == digest
        assert sha(Path(__file__).with_name(name)) == digest
    assert not deployment['gold_labels_uploaded'] and not deployment['oracle_clauses_uploaded']
    return m, tasks, labels


def scope_gate(recovered, comparison, global_increase, gate):
    return (recovered >= gate['target_caps_recovered_min']
        and comparison['composite_delta'] >= -gate['max_composite_loss']
        and min(comparison['type_deltas'].values()) >= -gate['max_type_loss']
        and global_increase <= gate['max_global_cap_false_positive_increase'])


def main():
    m, tasks, labels = verify_inputs()
    run = OUTPUT / 'run_results'
    receipt, done, preflight = parent.read(OUTPUT / 'receipt.json'), parent.read(run / 'completion.json'), parent.read(run / 'preflight.json')
    assert set(receipt) == {'calls.jsonl', 'completion.json', 'preflight.json', 'runtime.json'}
    for name, digest in receipt.items():
        assert sha(run / name) == digest
    assert done['status'] == 'complete' and done['calls_sha256'] == sha(run / 'calls.jsonl')
    assert preflight['source_sha256'] == m['implementation_sha256']['cctu_scope_runner.py']
    assert preflight['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    reference = parent.read(parent.OUTPUT / 'run_results/preflight.json')
    for key in ['model_sha256', 'loader_sha256', 'decoding', 'active_seconds_cap']:
        assert preflight[key] == reference[key]
    assert preflight['budgets'] == m['budget']
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == preflight['calls'] == 88
    assert len({c['id'] for c in calls}) == 88
    assert all(all(c[k] == v for k, v in t.items()) for c, t in zip(calls, tasks))
    assert max(c['prompt_tokens'] for c in calls) == preflight['max_prompt_tokens']
    assert all(0 < c['output_tokens'] <= c['max_new_tokens'] == 768 and c['prompt_tokens'] + 768 <= 16384 and c['seconds'] >= 0 for c in calls)
    old_calls = read_rows(parent.OUTPUT / 'run_results/calls.jsonl')
    old_decisions = [parent.score_call(c, labels[c['id']], parser) for c in old_calls for parser in ['strict', 'first_json']]
    assert json.loads(json.dumps(old_decisions)) == parent.read(parent.OUTPUT / 'comparison_decisions.json')
    old_strategies = parent.read(parent.OUTPUT / 'strategy_decisions.json')
    old_audit = parent.read(parent.OUTPUT / 'comparison_audit.json')
    new_decisions = [parent.score_call(c, labels[c['id']], parser) for c in calls for parser in ['strict', 'first_json']]
    reused = [d for d in old_decisions if d['arm'] != 'joint']
    pm = parent.read(parent.OUTPUT / 'frozen_panel/manifest.json')
    new_strategies, new_summary, _, _ = parent.summarize(new_decisions + reused, labels, pm['gates'])
    strategies, summaries, comparisons, gates = {}, {}, {}, {}
    for parser in ['strict', 'first_json']:
        for name, ss, sums in [('blocks', old_strategies, old_audit['summaries']), ('scope', new_strategies, new_summary)]:
            strategies[parser + '/' + name] = ss[parser + '/joint']
            summaries[parser + '/' + name] = sums[parser + '/joint']
        a, b = strategies[parser + '/blocks'], strategies[parser + '/scope']
        aa, bb = {r['id']: r for r in a}, {r['id']: r for r in b}
        cohort = m['target_ids']
        recovered = [i for i in cohort if bb[i]['fields']['max_calls']['exact'] and not aa[i]['fields']['max_calls']['exact']]
        lost = [i for i in cohort if aa[i]['fields']['max_calls']['exact'] and not bb[i]['fields']['max_calls']['exact']]
        global_ids = ['168', '108', '151', '89', '162']
        assert all(not labels[i]['max_calls'] for i in global_ids)
        negative_ids = [i for i in labels if not labels[i]['max_calls']]
        assert len(negative_ids) == 39
        contaminated = lambda r: bool(r['fields']['max_calls']['prediction']) or r['fields']['max_calls']['error'] is not None
        global_old = [i for i in global_ids if contaminated(aa[i])]
        global_new = [i for i in global_ids if contaminated(bb[i])]
        for mode in ['exact', 'semantic_exact']:
            key = parser + '/' + mode
            comparison = paired(a, b, labels, mode)
            comparisons[key] = comparison
            gates[key] = dict(passed=scope_gate(len(recovered)-len(lost), comparison, len(global_new)-len(global_old), m['gate']),
                recovered_caps=recovered, lost_caps=lost, composite_delta=comparison['composite_delta'], type_deltas=comparison['type_deltas'],
                global_budget_original_contaminated=global_old, global_budget_scope_contaminated=global_new,
                all_no_cap_original_contaminated=[i for i in negative_ids if contaminated(aa[i])],
                all_no_cap_scope_contaminated=[i for i in negative_ids if contaminated(bb[i])])
    cost = {}
    for name, selected in [('scope', calls), ('blocks_reused', [c for c in old_calls if c['arm'] == 'joint'])]:
        cost[name] = dict(calls=len(selected), cap_hits=sum(c['cap_hit'] for c in selected), **{k: sum(c[k] for c in selected) for k in ['prompt_tokens', 'output_tokens', 'seconds']})
    result = dict(status='complete_replay_verified', summaries=summaries, comparisons=comparisons, gates=gates, cost=cost,
        elapsed_seconds=done['elapsed_seconds'], original_labels_retained=True, audit_source_sha256=sha(Path(__file__)),
        caveats=['All 88 cases already exposed; no heldout confirmation', 'A combined selector and instruction change; effects cannot be attributed separately',
        'Post-result development candidate registered after two negative controls; original stop-rule extension explicitly documented', 'Parent strict gate failure and focused baseline results are unchanged',
        'Original source-label disagreements remain in scores; no downloaded checker Python executed'])
    for name, value in [('comparison_audit.json', result), ('comparison_decisions.json', new_decisions), ('strategy_decisions.json', strategies)]:
        (OUTPUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(dict(status=result['status'], summaries={k: dict(composite=v['composite_exact'], semantic=v['composite_semantic_exact'], types={f: x['exact'] for f, x in v['types'].items()}) for k, v in summaries.items()}, comparisons=comparisons, gates=gates, cost=cost), indent=2))


if __name__ == '__main__':
    main()
