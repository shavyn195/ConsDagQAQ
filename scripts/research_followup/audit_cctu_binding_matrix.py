"""CPU-only preregistered scoring; invalid output is abstention + conservative rejection."""
from collections import Counter
from functools import lru_cache
from itertools import combinations
import hashlib
import json
import zipfile
from cctu_binding_matrix import ROOT, OUT, ARMS, digest, read_rows, make_tasks, controlled_cases, parse, compile_value, group_allows, symbolic_allows
from cctu_temporal_semantics import parallel_actions


def read(p): return json.loads(p.read_text(encoding='utf8'))


@lru_cache(maxsize=4096)
def signature(groups, names):
    return tuple(sorted(tuple(sorted(c.items())) for c in parallel_actions(list(names), [list(g) for g in groups])))


def probe_batches(names, gold, domain):
    if domain == 'caps':
        top = max([3] + [v + 1 for v in gold.values()])
        return [[n] * k for n in names for k in range(1, top + 1)]
    # All nonempty distinct subsets, plus individual repetition boundaries and gold groups.
    batches = {tuple(g) for k in range(1, len(names) + 1) for g in combinations(names, k)}
    for n in names:
        for k in range(2, max([2] + [g.count(n) + 1 for g in gold]) + 1): batches.add(tuple([n] * k))
    batches.update(tuple(sorted(g)) for g in gold)
    return [list(b) for b in sorted(batches)]


def allows(batch, compiled, domain):
    if domain == 'caps': return all(c <= compiled.get(n, float('inf')) for n, c in Counter(batch).items())
    return group_allows(batch, compiled)


def score(call, gold, parser):
    arm, names = call['arm'], call['names']
    domain = 'caps' if arm.startswith('caps') else 'parallel'
    error = None; value = compiled = None
    try:
        if call['cap_hit']: raise ValueError('generation cap hit')
        value = parse(call['raw'], parser)
        compiled = compile_value(value, arm, names)
    except (ValueError, TypeError, KeyError) as exc: error = str(exc)
    exact = False
    if error is None:
        if domain == 'caps': exact = compiled == gold
        else: exact = signature(tuple(tuple(g) for g in compiled), tuple(names)) == signature(tuple(tuple(g) for g in gold), tuple(names))
    batches = probe_batches(names, gold, domain)
    # Independent integer / cardinality predicate must agree on every evaluated valid output.
    target = [allows(b, gold, domain) for b in batches]
    decisions = [False if error else allows(b, compiled, domain) for b in batches]
    if error is None:
        assert decisions == [symbolic_allows(b, value, arm, names) for b in batches], (call['id'], arm)
    row = dict(id=call['id'], arm=arm, cohort=call['cohort'], family=call['family'], valid=error is None,
               exact=exact, error=error, prediction=compiled, target=gold,
               allowed=sum(target), forbidden=len(target)-sum(target),
               false_allow=sum(p and not t for p, t in zip(decisions, target)),
               false_reject=sum(t and not p for p, t in zip(decisions, target)))
    if domain == 'caps':
        row['missing_members'] = len(set(gold) - set(compiled or {}))
        row['extra_members'] = len(set(compiled or {}) - set(gold))
        row['wrong_limits'] = sum(compiled[n] != gold[n] for n in set(compiled or {}) & set(gold))
    return row


def summarize(rows):
    result = dict(cases=len(rows), valid=sum(r['valid'] for r in rows), exact=sum(r['exact'] for r in rows))
    for k in ['allowed', 'forbidden', 'false_allow', 'false_reject', 'missing_members', 'extra_members', 'wrong_limits']:
        if any(k in r for r in rows): result[k] = sum(r.get(k, 0) for r in rows)
    result['false_allow_rate'] = result['false_allow'] / result['forbidden'] if result['forbidden'] else None
    result['false_reject_rate'] = result['false_reject'] / result['allowed'] if result['allowed'] else None
    return result


def compare(base, candidate):
    b = {r['id']: r for r in base}; c = {r['id']: r for r in candidate}; assert b.keys() == c.keys()
    wins = [i for i in b if c[i]['exact'] and not b[i]['exact']]
    losses = [i for i in b if b[i]['exact'] and not c[i]['exact']]
    neg_loss = [i for i in losses if not b[i]['target']]
    return dict(exact_gain=len(wins)-len(losses), wins=wins, losses=losses, negative_control_losses=neg_loss)


def verify_inputs():
    p = OUT / 'frozen_panel'; m = read(p / 'manifest.json')
    for name, h in m['hashes'].items(): assert digest(p / name) == h, name
    for name, h in m['source_sha256'].items(): assert digest(ROOT / name) == h, name
    parent = ROOT / 'outputs/cctu_typed_extraction_20261128_v1/frozen_panel'
    assert digest(parent / 'manifest.json') == m['parent_manifest_sha256']
    assert (p / 'source_panel.jsonl').read_bytes() == (parent / 'source_panel.jsonl').read_bytes()
    assert (p / 'official_labels.jsonl').read_bytes() == (parent / 'labels.jsonl').read_bytes()
    controlled = read_rows(p / 'controlled_labels.jsonl'); assert controlled == controlled_cases()
    tasks = read_rows(p / 'panel.jsonl')
    assert tasks == make_tasks(read_rows(p / 'source_panel.jsonl'), controlled)
    return m, tasks


def main():
    m, tasks = verify_inputs()
    reg = read(OUT / 'auditor_registration.json')
    assert reg['manifest_sha256'] == digest(OUT / 'frozen_panel/manifest.json')
    assert reg['sources_zip_sha256'] == digest(OUT / 'auditor_sources.zip')
    with zipfile.ZipFile(OUT / 'auditor_sources.zip') as z:
        for name, h in m['source_sha256'].items(): assert hashlib.sha256(z.read(name)).hexdigest() == h
    run = OUT / 'run_results'; receipt = read(OUT / 'receipt.json')
    assert set(receipt) == {'calls.jsonl', 'completion.json', 'preflight.json', 'runtime.json'}
    for name, h in receipt.items(): assert digest(run / name) == h
    done, flight = read(run / 'completion.json'), read(run / 'preflight.json')
    assert done['status'] == 'complete' and done['calls_sha256'] == digest(run / 'calls.jsonl')
    assert flight['manifest_sha256'] == reg['manifest_sha256']
    assert flight['source_sha256'] == m['implementation_sha256']['cctu_binding_runner.py']
    reference = read(ROOT / 'outputs/cctu_typed_extraction_20261128_v1/run_results/preflight.json')
    for key in ['model_sha256', 'loader_sha256', 'decoding']: assert flight[key] == reference[key], key
    assert flight['active_seconds_cap'] == 3600 and flight['budgets'] == m['budget']
    calls = read_rows(run / 'calls.jsonl')
    assert len(calls) == len(tasks) == done['calls'] == flight['calls'] == 544
    assert len({(c['id'], c['arm']) for c in calls}) == 544
    for c, t in zip(calls, tasks):
        assert all(c[k] == v for k, v in t.items())
        assert 0 < c['output_tokens'] <= 768 and c['prompt_tokens'] + 768 <= 16384 and c['seconds'] >= 0
    assert max(c['prompt_tokens'] for c in calls) == flight['max_prompt_tokens']
    official = {r['id']: r for r in read_rows(OUT / 'frozen_panel/official_labels.jsonl')}
    controlled = {r['id']: r for r in read_rows(OUT / 'frozen_panel/controlled_labels.jsonl')}
    rows = {}; summaries = {}; comparisons = {}; gates = {}
    for parser in ['strict', 'first_json']:
        rows[parser] = []
        for c in calls:
            g = controlled[c['id']]['gold'] if c['cohort'] == 'controlled' else official[c['id']]['max_calls' if c['arm'].startswith('caps') else 'parallel_groups']
            rows[parser].append(score(c, g, parser))
        for cohort in ['natural', 'controlled']:
            for arm in ARMS:
                subset = [r for r in rows[parser] if r['cohort'] == cohort and r['arm'] == arm]
                summaries[f'{parser}/{cohort}/{arm}'] = summarize(subset)
                if cohort == 'controlled':
                    for family in sorted({r['family'] for r in subset}):
                        summaries[f'{parser}/{cohort}/{arm}/{family}'] = summarize([r for r in subset if r['family'] == family])
            for baseline, candidate in [('caps_sparse', 'caps_dense'), ('caps_sparse', 'caps_rules'), ('caps_dense', 'caps_rules'), ('parallel_flat', 'parallel_rules')]:
                b = [r for r in rows[parser] if r['cohort'] == cohort and r['arm'] == baseline]
                c = [r for r in rows[parser] if r['cohort'] == cohort and r['arm'] == candidate]
                comparisons[f'{parser}/{cohort}/{candidate}_vs_{baseline}'] = compare(b, c)
        for domain, threshold, baselines in [('caps', 5, ['caps_sparse', 'caps_dense']), ('parallel', 3, ['parallel_flat'])]:
            arm = domain + '_rules'
            cs = summaries[f'{parser}/controlled/{arm}']
            families = [v for k, v in summaries.items() if k.startswith(f'{parser}/controlled/{arm}/')]
            controls_pass = cs['exact'] / cs['cases'] >= .9 and all(v['exact'] / v['cases'] >= .8 for v in families)
            comps = [comparisons[f'{parser}/natural/{arm}_vs_{b}'] for b in baselines]
            gates[f'{parser}/{domain}'] = dict(passed=controls_pass and all(c['exact_gain'] >= threshold and len(c['negative_control_losses']) <= 2 for c in comps), controlled_pass=controls_pass, required_gain=threshold)
    cost = {a: dict(calls=sum(c['arm'] == a for c in calls), cap_hits=sum(c['cap_hit'] for c in calls if c['arm'] == a),
                    **{k: sum(c[k] for c in calls if c['arm'] == a) for k in ['prompt_tokens', 'output_tokens', 'seconds']}) for a in ARMS}
    result = dict(status='complete_replay_verified', calls=len(calls), summaries=summaries, comparisons=comparisons,
                  gates=gates, cost=cost, elapsed_seconds=done['elapsed_seconds'],
                  limitations=['Natural labels are official fragment labels, not independently adjudicated source truth.',
                               'All natural cases previously exposed; controlled cases are generated development diagnostics.',
                               'One call and 768 output-token ceiling each, not equal realized computation.',
                               'Parallel symmetry is inherited and cannot express unilateral requirements.',
                               'Fixed probes are diagnostic, not natural trajectory frequencies or complete task success.'])
    (OUT / 'comparison_decisions.json').write_text(json.dumps(rows, indent=2), encoding='utf8')
    (OUT / 'comparison_audit.json').write_text(json.dumps(result, indent=2), encoding='utf8')
    print(json.dumps(dict(status=result['status'], gates=gates, cost=cost, summaries={k:v for k,v in summaries.items() if k.count('/') == 2}), indent=2))


if __name__ == '__main__': main()
