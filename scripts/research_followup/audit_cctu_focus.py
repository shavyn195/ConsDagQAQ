"""Replay one fixed baseline control; preserve both parsers and all parent scores."""
from __future__ import annotations
from collections import Counter
import hashlib
import json
from pathlib import Path
import zipfile

import audit_cctu_typed as parent
from cctu_order_probe import read_rows, sha
from cctu_type_focus import focused_tasks

ROOT = parent.ROOT
OUTPUT = ROOT / 'outputs/cctu_type_focus_20261128_v1'
FIELDS = parent.FIELDS


def verify_inputs():
    pm, old_tasks, labels = parent.verify_inputs()
    panel = OUTPUT / 'frozen_panel'
    manifest = parent.read(panel / 'manifest.json')
    deployment = parent.read(OUTPUT / 'deployment.json')
    assert manifest['parent_manifest_sha256'] == sha(parent.OUTPUT / 'frozen_panel/manifest.json')
    assert manifest['parent_results_sha256'] == sha(parent.OUTPUT / 'run_results/calls.jsonl')
    for name in ['panel', 'source_panel', 'labels']:
        assert sha(panel / (name + '.jsonl')) == manifest[name + '_sha256']
    for name in ['source_panel', 'labels']:
        assert (panel / (name + '.jsonl')).read_bytes() == (parent.OUTPUT / 'frozen_panel' / (name + '.jsonl')).read_bytes()
    tasks = read_rows(panel / 'panel.jsonl')
    assert tasks == focused_tasks(old_tasks) and len(tasks) == 264
    assert len({(t['id'], t['arm']) for t in tasks}) == 264
    # Independent deletion check: each replacement is a parent sentence deletion;
    # no word reordering, new instructions, user evidence or budget changes.
    originals = {(t['id'], t['arm']): t for t in old_tasks}
    for t in tasks:
        old = originals[t['id'], t['arm']]
        assert {k: v for k, v in t.items() if k != 'messages'} == {k: v for k, v in old.items() if k != 'messages'}
        assert t['messages'][1:] == old['messages'][1:]
        assert t['messages'][0]['role'] == old['messages'][0]['role']
        before = old['messages'][0]['content'].split('. ')
        after = t['messages'][0]['content'].split('. ')
        it = iter(before)
        assert all(any(sentence == candidate for candidate in it) for sentence in after)
        assert len(before) - len(after) == (3 if t['arm'] == 'independent_parallel' else 5)
    assert sha(Path(__file__).with_name('cctu_type_focus.py')) == manifest['task_factory_sha256']
    assert sha(Path(__file__).with_name('cctu_typed_runner.py')) == manifest['parent_runner_sha256']
    # Runner and waiter have no behavior change except count and entry point.
    assert Path(__file__).with_name('cctu_focus_runner.py').read_text() == Path(__file__).with_name('cctu_typed_runner.py').read_text().replace('len(tasks)==352', 'len(tasks)==264')
    assert Path(__file__).with_name('cctu_focus_waiter.py').read_text() == Path(__file__).with_name('cctu_typed_waiter.py').read_text().replace('cctu_typed_runner.py', 'cctu_focus_runner.py')
    assert sha(ROOT / 'reports/cctu_type_focus_protocol_20261128.md') == manifest['protocol_sha256']
    with zipfile.ZipFile(OUTPUT / 'deployed_sources.zip') as z:
        for name, digest in deployment['files'].items():
            assert hashlib.sha256(z.read(name)).hexdigest() == digest
        assert hashlib.sha256(z.read('scripts/research_followup/cctu_type_focus.py')).hexdigest() == manifest['task_factory_sha256']
        assert hashlib.sha256(z.read('scripts/research_followup/cctu_typed_extraction.py')).hexdigest() == pm['task_factory_sha256']
    for name, digest in manifest['implementation_sha256'].items():
        assert deployment['files']['scripts/research_followup/' + name] == digest
        assert sha(Path(__file__).with_name(name)) == digest
    assert not deployment['gold_labels_uploaded'] and not deployment['oracle_clauses_uploaded']
    return manifest, tasks, labels


def paired(a, b, labels, mode):
    aa, bb = {r['id']: r for r in a}, {r['id']: r for r in b}
    assert set(aa) == set(bb) == set(labels)
    return dict(wins=[i for i in labels if bb[i][mode] and not aa[i][mode]],
        losses=[i for i in labels if aa[i][mode] and not bb[i][mode]],
        composite_delta=sum(bb[i][mode] - aa[i][mode] for i in labels),
        type_deltas={f: sum(bb[i]['fields'][f][mode] - aa[i]['fields'][f][mode] for i in labels) for f in FIELDS})


def main():
    manifest, tasks, labels = verify_inputs()
    run = OUTPUT / 'run_results'
    receipt, done, preflight = parent.read(OUTPUT / 'receipt.json'), parent.read(run / 'completion.json'), parent.read(run / 'preflight.json')
    assert set(receipt) == {'calls.jsonl', 'completion.json', 'preflight.json', 'runtime.json'}
    for name, digest in receipt.items():
        assert sha(run / name) == digest
    assert done['status'] == 'complete' and done['calls_sha256'] == sha(run / 'calls.jsonl')
    assert preflight['source_sha256'] == manifest['implementation_sha256']['cctu_focus_runner.py']
    assert preflight['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    reference = parent.read(parent.OUTPUT / 'run_results/preflight.json')
    for key in ['model_sha256', 'loader_sha256', 'decoding', 'active_seconds_cap']:
        assert preflight[key] == reference[key]
    assert preflight['budgets'] == manifest['budget']
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == preflight['calls'] == 264
    assert all(all(c[k] == v for k, v in t.items()) for c, t in zip(calls, tasks))
    assert len({(c['id'], c['arm']) for c in calls}) == 264
    assert max(c['prompt_tokens'] for c in calls) == preflight['max_prompt_tokens']
    assert all(0 < c['output_tokens'] <= c['max_new_tokens'] == 256 and c['prompt_tokens'] + c['max_new_tokens'] <= 16384 and c['seconds'] >= 0 for c in calls)
    old_calls = read_rows(parent.OUTPUT / 'run_results/calls.jsonl')
    old_decisions = [parent.score_call(c, labels[c['id']], p) for c in old_calls for p in ['strict', 'first_json']]
    # Stored JSON round-trip removes tuple/list distinctions without changing data.
    assert json.loads(json.dumps(old_decisions)) == parent.read(parent.OUTPUT / 'comparison_decisions.json')
    old_strategies = parent.read(parent.OUTPUT / 'strategy_decisions.json')
    old_audit = parent.read(parent.OUTPUT / 'comparison_audit.json')
    new_decisions = [parent.score_call(c, labels[c['id']], p) for c in calls for p in ['strict', 'first_json']]
    reused = [d for d in old_decisions if d['arm'] == 'joint']
    pm = parent.read(parent.OUTPUT / 'frozen_panel/manifest.json')
    strategies, summaries, _, _ = parent.summarize(new_decisions + reused, labels, pm['gates'])
    comparisons, gates, errors = {}, {}, {}
    for parser in ['strict', 'first_json']:
        assert summaries[parser + '/joint'] == old_audit['summaries'][parser + '/joint']
        for mode in ['exact', 'semantic_exact']:
            key = parser + '/' + mode
            control = paired(old_strategies[parser + '/independent'], strategies[parser + '/independent'], labels, mode)
            advantage = paired(strategies[parser + '/independent'], strategies[parser + '/joint'], labels, mode)
            comparisons[key] = dict(focused_vs_old=control, joint_vs_focused=advantage)
            gates[key] = dict(baseline_definition_sensitivity=control['composite_delta'] >= manifest['gate']['min_focused_composite_gain'],
                joint_advantage=advantage['composite_delta'] >= manifest['gate']['joint_remaining_gain'] and min(advantage['type_deltas'].values()) >= -manifest['gate']['max_type_loss'])
        for name, ds in [('old_independent', old_decisions), ('focused_independent', new_decisions)]:
            selected = [d for d in ds if d['parser'] == parser and d['arm'] != 'joint']
            errors[parser + '/' + name] = dict(parse_errors=dict(Counter(d['parse_error'] for d in selected if d['parse_error'])),
                field_errors=dict(Counter(f['error'] for d in selected for f in d['fields'].values() if f['error'])), cap_hits=sum(d['cap_hit'] for d in selected))
    cost = {}
    for name, cs in [('focused_independent', calls), ('old_independent', [c for c in old_calls if c['arm'] != 'joint']), ('joint_reused', [c for c in old_calls if c['arm'] == 'joint'])]:
        cost[name] = dict(calls=len(cs), cap_hits=sum(c['cap_hit'] for c in cs), **{k: sum(c[k] for c in cs) for k in ['prompt_tokens', 'output_tokens', 'seconds']})
    result = dict(status='complete_replay_verified', summaries=summaries, comparisons=comparisons, gates=gates, errors=errors, cost=cost,
        elapsed_seconds=done['elapsed_seconds'], original_labels_retained=True, parent_result_sha256=manifest['parent_results_sha256'],
        source_sha256=sha(Path(__file__)), caveats=['All 88 cases already exposed development data', 'Parent strict gate failure remains unchanged',
        'Only irrelevant type definitions removed; not a verbatim official reproduction', 'No fresh joint inference; costs measured at different times',
        'Evidence selector can omit global constraints; original source/label disagreements retained'])
    for name, value in [('comparison_audit.json', result), ('comparison_decisions.json', new_decisions), ('strategy_decisions.json', strategies)]:
        (OUTPUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(dict(status=result['status'], summaries={k: dict(composite=v['composite_exact'], semantic=v['composite_semantic_exact'], types={f: x['exact'] for f, x in v['types'].items()}) for k, v in summaries.items()}, comparisons=comparisons, gates=gates, cost=cost), indent=2))


if __name__ == '__main__':
    main()
