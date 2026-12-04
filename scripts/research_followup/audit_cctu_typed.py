"""CPU replay of frozen typed extraction, including original checker labels.

No downloaded Python is imported or executed. The second parallel-signature
implementation enumerates unions of declared groups and checks each batch.
"""
from __future__ import annotations
from collections import Counter
from itertools import combinations
import hashlib
import json
from pathlib import Path
import zipfile

from cctu_order_probe import read_rows, sha
from cctu_typed_extraction import typed_tasks
from cctu_temporal_semantics import parallel_actions
from audit_cctu_order_results import reachability

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'outputs/cctu_typed_extraction_20261128_v1'
FIELDS = ('edges', 'parallel_groups', 'max_calls')
ARMS = dict(independent_order='edges', independent_parallel='parallel_groups', independent_caps='max_calls')


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def unique_object(pairs):
    value = {}
    for k, v in pairs:
        if k in value:
            raise ValueError('duplicate JSON key: ' + k)
        value[k] = v
    return value


def parse_object(raw, parser):
    decoder = json.JSONDecoder(object_pairs_hook=unique_object)
    value, end = decoder.raw_decode(raw.lstrip())
    tail = raw.lstrip()[end:]
    if parser == 'strict' and tail.strip():
        raise ValueError('trailing text')
    if not isinstance(value, dict):
        raise ValueError('object required')
    return value, tail


def group_key(counts):
    return tuple(sorted(counts.items()))


def canonical_groups(groups, names):
    if not isinstance(groups, list):
        raise ValueError('parallel_groups must be a list')
    result = set()
    for group in groups:
        if not isinstance(group, list) or not group:
            raise ValueError('nonempty group list required')
        if any(not isinstance(n, str) or n not in names for n in group):
            raise ValueError('unknown parallel tool')
        result.add(group_key(Counter(group)))
    return sorted(result)


def exhaustive_parallel_signature(groups, names):
    """Independent group-union enumeration; minimal legal batches per seed.

    Every minimal legal batch consists of a seed and a union (Counter max) of
    one satisfied declared group for each constrained tool in that batch.
    This finite enumeration is exact, without simulating downloaded handlers.
    """
    counters = [Counter(dict(k)) for k in canonical_groups(groups, names)]
    unions = {()}
    for group in counters:
        unions |= {group_key(Counter(dict(u)) | group) for u in list(unions)}
        if len(unions) > 100000:
            raise ValueError('parallel signature state limit')
    result = set()
    for seed in names:
        candidates = {group_key(Counter(dict(u)) | Counter({seed: 1})) for u in unions}
        legal = []
        for candidate in candidates:
            counts = Counter(dict(candidate))
            ok = True
            for n in counts:
                options = [g for g in counters if n in g]
                if options and not any(all(counts[k] >= v for k, v in g.items()) for g in options):
                    ok = False
                    break
            if ok:
                legal.append(counts)
        result.update(group_key(c) for c in legal if not any(o != c and o <= c for o in legal))
    return sorted(result)


def normalize(field, value, names):
    if field == 'edges':
        if not isinstance(value, list):
            raise ValueError('edges must be a list')
        for edge in value:
            if not isinstance(edge, list) or len(edge) != 2 or any(not isinstance(n, str) for n in edge):
                raise ValueError('invalid edge')
        return sorted(reachability(value, names))
    if field == 'parallel_groups':
        return canonical_groups(value, names)
    if not isinstance(value, dict) or any(not isinstance(n, str) or n not in names or type(v) is not int or v < 0 for n, v in value.items()):
        raise ValueError('max_calls requires catalog tools and nonnegative integers')
    return sorted(value.items())


def score_call(call, gold, parser):
    fields = FIELDS if call['arm'] == 'joint' else (ARMS[call['arm']],)
    parsed = None
    parse_error = None
    tail = ''
    try:
        parsed, tail = parse_object(call['raw'], parser)
        if set(parsed) - set(fields):
            raise ValueError('unexpected object fields')
    except (ValueError, TypeError) as exc:
        parse_error = str(exc)
    decisions = {}
    for field in fields:
        target = normalize(field, gold[field], call['names'])
        prediction = []
        semantic_prediction = semantic_target = None
        error = parse_error
        field_complete_before_cap = False
        try:
            if error:
                raise ValueError(error)
            if field not in parsed:
                raise ValueError('missing field')
            prediction = normalize(field, parsed[field], call['names'])
            field_complete_before_cap = True
            if field == 'parallel_groups':
                semantic_prediction = exhaustive_parallel_signature(parsed[field], call['names'])
                semantic_target = exhaustive_parallel_signature(gold[field], call['names'])
                # Different algorithms agree on every gold and valid prediction.
                assert semantic_prediction == sorted(group_key(c) for c in parallel_actions(call['names'], parsed[field]))
                assert semantic_target == sorted(group_key(c) for c in parallel_actions(call['names'], gold[field]))
            if call['cap_hit']:
                raise ValueError('output_cap')
        except (ValueError, TypeError, KeyError) as exc:
            error = str(exc)
        exact = error is None and prediction == target
        decisions[field] = dict(exact=exact, semantic_exact=(error is None and semantic_prediction == semantic_target) if field == 'parallel_groups' else exact,
            error=error, prediction=prediction, target=target,
            missing=sorted(set(target) - set(prediction)), extra=sorted(set(prediction) - set(target)),
            field_complete_before_cap=field_complete_before_cap,
            parallel_signature=semantic_prediction, target_parallel_signature=semantic_target)
    return dict(id=call['id'], arm=call['arm'], parser=parser, fields=decisions,
        parse_error=parse_error, trailing_text=tail, cap_hit=call['cap_hit'],
        first_object_closed=parsed is not None)


def verify_inputs():
    p = OUTPUT / 'frozen_panel'
    manifest = read(p / 'manifest.json')
    deployment = read(OUTPUT / 'deployment.json')
    for name in ['panel', 'source_panel', 'labels']:
        assert sha(p / (name + '.jsonl')) == manifest[name + '_sha256']
    panel = read_rows(p / 'source_panel.jsonl')
    tasks = read_rows(p / 'panel.jsonl')
    labels = {r['id']: r for r in read_rows(p / 'labels.jsonl')}
    assert len(panel) == len(labels) == 88 and len(tasks) == 352
    assert tasks == typed_tasks(panel)
    parents = []
    for folder, filename in [('cctu_coverage_diagnostic_20261128_v1', 'panel.jsonl'), ('cctu_coverage_confirmation_20261128_v1', 'source_panel.jsonl')]:
        parent = ROOT / 'outputs' / folder / 'frozen_panel'
        assert sha(parent / 'manifest.json') == manifest['parent_manifests'][folder]
        parents.extend(read_rows(parent / filename))
    assert panel == parents
    assert sha(Path(__file__).with_name('cctu_typed_extraction.py')) == manifest['task_factory_sha256']
    assert sha(Path(__file__).with_name('cctu_coverage_diagnostic.py')) == manifest['selector_sha256']
    semantic_path = ROOT / 'outputs/cctu_temporal_semantics_20261128_v1/audit.json'
    assert sha(semantic_path) == manifest['semantic_audit_sha256']
    semantic = read(semantic_path)
    base = ROOT / 'outputs/cctu_feasibility_20261128_v1'
    source_path, archive = base / 'source/mirror_input_data.jsonl', base / 'source/github_main.zip'
    assert sha(source_path) == semantic['data_sha256']
    assert sha(archive) == semantic['archive_sha256']
    # Inspect only the selected records; do not use unexposed source cases.
    originals = {str(r['id']): r for r in read_rows(source_path) if str(r['id']) in labels}
    with zipfile.ZipFile(archive) as z:
        assert hashlib.sha256(z.read('CCTU-main/utils/constraint_checker/handlers/tool.py')).hexdigest() == semantic['handler_sha256']
        for row in panel:
            original = originals[row['id']]
            assert row['messages'] == original['messages'] and row['tools'] == json.loads(original['tools'])
            assert row['names'] == [t.get('function', t)['name'] for t in row['tools']]
            order, parallel, caps, files = [], [], {}, []
            for i, constraint in enumerate(original['constraints_list']):
                if tuple(constraint[:2]) not in {('Behavior', 'Sequential Dependencies'), ('Behavior', 'Parallel Dependencies'), ('Resource', 'Specific Tool Call Count')}:
                    continue
                path = f"CCTU-main/data/check_code/{row['id']}/check_constraint_{i}.json"
                b = z.read(path)
                value = json.loads(b)
                files.append(dict(path=path, sha256=hashlib.sha256(b).hexdigest(), kind=constraint[:2], payload=value))
                if 'order_constraints' in value:
                    order = value['order_constraints']
                if 'parallel_groups' in value:
                    parallel = value['parallel_groups']
                for n, count in value.get('max_calls_per_tool', {}).items():
                    if str(count).lower() != 'inf':
                        caps[n] = int(count)
            gold = labels[row['id']]
            assert gold['files'] == files and gold['parallel_groups'] == parallel and gold['max_calls'] == caps
            edges = [[a, b] for chain in order for a, b in zip(chain, chain[1:])]
            assert reachability(edges, row['names']) == set(map(tuple, gold['edges']))
    with zipfile.ZipFile(OUTPUT / 'deployed_sources.zip') as z:
        for name, digest in deployment['files'].items():
            assert hashlib.sha256(z.read(name)).hexdigest() == digest
        for name, key in [('cctu_typed_extraction.py', 'task_factory_sha256'), ('cctu_coverage_diagnostic.py', 'selector_sha256')]:
            assert hashlib.sha256(z.read('scripts/research_followup/' + name)).hexdigest() == manifest[key]
    for name, digest in manifest['implementation_sha256'].items():
        assert deployment['files']['scripts/research_followup/' + name] == digest
        assert sha(Path(__file__).with_name(name)) == digest
    assert deployment['gold_labels_uploaded'] is False and deployment['oracle_clauses_uploaded'] is False
    return manifest, tasks, labels


def summarize(decisions, labels, gates):
    strategies, summaries, paired, gate_results = {}, {}, {}, {}
    for parser in ['strict', 'first_json']:
        lookup = {(d['id'], d['arm']): d for d in decisions if d['parser'] == parser}
        for strategy in ['independent', 'joint']:
            rows = []
            for ident, gold in labels.items():
                fs = lookup[ident, 'joint']['fields'] if strategy == 'joint' else {field: lookup[ident, arm]['fields'][field] for arm, field in ARMS.items()}
                rows.append(dict(id=ident, fields=fs, exact=all(v['exact'] for v in fs.values()),
                    semantic_exact=all(v['semantic_exact'] for v in fs.values())))
            strategies[parser + '/' + strategy] = rows
            summaries[parser + '/' + strategy] = dict(total=len(rows), composite_exact=sum(r['exact'] for r in rows),
                composite_semantic_exact=sum(r['semantic_exact'] for r in rows),
                types={field: dict(exact=sum(r['fields'][field]['exact'] for r in rows),
                    semantic_exact=sum(r['fields'][field]['semantic_exact'] for r in rows),
                    invalid=sum(r['fields'][field]['error'] is not None for r in rows),
                    gold_present=sum(bool(g[field]) for g in labels.values()),
                    exact_when_present=sum(r['fields'][field]['exact'] for r in rows if labels[r['id']][field]),
                    invalid_ids=[r['id'] for r in rows if r['fields'][field]['error']],
                    mismatched_ids=[r['id'] for r in rows if not r['fields'][field]['exact']]) for field in FIELDS})
        a = {r['id']: r for r in strategies[parser + '/independent']}
        b = {r['id']: r for r in strategies[parser + '/joint']}
        for mode in ['exact', 'semantic_exact']:
            wins = [i for i in labels if b[i][mode] and not a[i][mode]]
            losses = [i for i in labels if a[i][mode] and not b[i][mode]]
            deltas = {f: sum(b[i]['fields'][f][mode] - a[i]['fields'][f][mode] for i in labels) for f in FIELDS}
            paired[parser + '/' + mode] = dict(wins=wins, losses=losses, delta=len(wins)-len(losses), type_deltas=deltas)
            gate_results[parser + '/' + mode] = dict(passed=len(wins)-len(losses) >= gates['min_composite_exact_gain'] and min(deltas.values()) >= -gates['max_individual_type_exact_loss'], composite_delta=len(wins)-len(losses), type_deltas=deltas)
        mixed = [i for i, g in labels.items() if not g['edges'] and (g['parallel_groups'] or g['max_calls'])]
        clean = [i for i, g in labels.items() if g['edges'] and not g['parallel_groups'] and not g['max_calls']]
        contamination = lambda r: bool(r['fields']['edges']['prediction']) or r['fields']['edges']['error'] is not None
        old = [i for i in mixed if contamination(a[i])]
        new = [i for i in mixed if contamination(b[i])]
        clean_delta = sum(b[i]['fields']['edges']['exact'] - a[i]['fields']['edges']['exact'] for i in clean)
        gate_results[parser + '/mechanism'] = dict(passed=len(old)-len(new) >= gates['min_type_contamination_reduction'] and clean_delta >= -gates['max_clean_order_exact_loss'], mixed_total=len(mixed), independent_contaminated=old, joint_contaminated=new, net_reduction=len(old)-len(new), clean_order_total=len(clean), clean_order_exact_delta=clean_delta)
    return strategies, summaries, paired, gate_results


def main():
    manifest, tasks, labels = verify_inputs()
    run = OUTPUT / 'run_results'
    receipt, done, preflight = read(OUTPUT / 'receipt.json'), read(run / 'completion.json'), read(run / 'preflight.json')
    for name, digest in receipt.items():
        assert sha(run / name) == digest
    assert done['status'] == 'complete' and sha(run / 'calls.jsonl') == done['calls_sha256']
    assert preflight['source_sha256'] == manifest['implementation_sha256']['cctu_typed_runner.py']
    assert preflight['manifest_sha256'] == sha(OUTPUT / 'frozen_panel/manifest.json')
    reference = read(ROOT / 'outputs/cctu_feasibility_20261128_v1/run_results/preflight.json')
    for key in ['model_sha256', 'loader_sha256', 'decoding']:
        assert preflight[key] == reference[key]
    assert preflight['budgets'] == manifest['budget']
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == 352
    assert all(all(c[k] == v for k, v in t.items()) for c, t in zip(calls, tasks))
    assert len({(c['id'], c['arm']) for c in calls}) == 352
    assert max(c['prompt_tokens'] for c in calls) == preflight['max_prompt_tokens']
    assert all(0 < c['output_tokens'] <= c['max_new_tokens'] and c['prompt_tokens'] + c['max_new_tokens'] <= 16384 and c['seconds'] >= 0 for c in calls)
    decisions = [score_call(c, labels[c['id']], parser) for c in calls for parser in ['strict', 'first_json']]
    strategies, summaries, paired, gates = summarize(decisions, labels, manifest['gates'])
    cost = {}
    for arm in list(ARMS) + ['joint', 'independent']:
        selected = [c for c in calls if (c['arm'] in ARMS if arm == 'independent' else c['arm'] == arm)]
        cost[arm] = dict(calls=len(selected), cap_hits=sum(c['cap_hit'] for c in selected), **{k: sum(c[k] for c in selected) for k in ['prompt_tokens', 'output_tokens', 'seconds']})
    result = dict(status='complete_replay_verified', summaries=summaries, paired=paired, gates=gates, cost=cost,
        elapsed_seconds=done['elapsed_seconds'], original_labels_retained=True, audit_source_sha256=sha(Path(__file__)),
        scoring_notes=['Raw normalized multiset groups are primary; exact semantic signatures also reported', 'Generation cap is a failure even if the first object is closed', 'Duplicate keys and unexpected fields fail; each missing or invalid requested field is preserved independently'],
        caveats=['88 exposed development cases; no heldout confirmation', 'Extraction score is not execution success or novelty evidence', 'Three independent inputs vs one joint input; generation ceilings equal but compute is unequal', 'Original conflicting labels retained; source disagreements are a separate audit'])
    for filename, value in [('comparison_audit.json', result), ('comparison_decisions.json', decisions), ('strategy_decisions.json', strategies)]:
        (OUTPUT / filename).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(dict(status=result['status'], summaries=summaries, paired=paired, gates=gates, cost=cost), indent=2))


if __name__ == '__main__':
    main()
