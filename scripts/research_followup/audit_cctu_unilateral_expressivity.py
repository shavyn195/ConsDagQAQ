"""CPU-only exhaustive audit of positive same-turn implication encoding.

Read archived checker source as text only. Never import downloaded code.
Original experiment labels, raw outputs and frozen scorers remain intact.
"""
from collections import Counter
from itertools import product
from pathlib import Path
import hashlib
import json
import time
import zipfile
from cctu_binding_matrix import ROOT, digest, group_allows
from cctu_temporal_semantics import validate_trace

OUT = ROOT / 'outputs/cctu_unilateral_expressivity_20261128_v1'
PROTOCOL = ROOT / 'reports/cctu_unilateral_expressivity_protocol_20261128.md'


def compile_positive_rules(names, requirements):
    """Each positive seed closes under constant per-turn multiplicity rules.

    requirements[i][j]=k means count(i)>0 => count(j)>=k, not k times
    the number of i invocations. Diagonal entries are permitted here.
    """
    n = len(names)
    if len(requirements) != n or any(len(row) != n for row in requirements):
        raise ValueError('square matrix required')
    if len(set(names)) != n or any(type(v) is not int or v < 0 for row in requirements for v in row):
        raise ValueError('distinct names and nonnegative integer thresholds required')
    groups = []
    for seed in range(n):
        counts = [int(i == seed) for i in range(n)]
        while True:
            updated = counts[:]
            for i in range(n):
                if counts[i]:
                    updated = [max(v, requirements[i][j]) for j, v in enumerate(updated)]
            if updated == counts: break
            counts = updated
        groups.append([name for name, count in zip(names, counts) for _ in range(count)])
    return [list(g) for g in sorted({tuple(sorted(g)) for g in groups})]


def direct_allows(counts, requirements):
    # Independent truth follows the implication definition, with no group expansion.
    return all(not counts[i] or all(counts[j] >= threshold for j, threshold in enumerate(row))
               for i, row in enumerate(requirements))


def list_group_allows(batch, groups):
    # Third implementation uses list occurrence queries, not Counter or closure.
    for name in set(batch):
        options = [g for g in groups if name in g]
        if options and not any(all(batch.count(x) >= g.count(x) for x in set(g)) for g in options):
            return False
    return True


def verify_matrix(names, requirements, multiplicities):
    groups = compile_positive_rules(names, requirements)
    checked, legal, forbidden = 0, 0, 0
    for counts in product(multiplicities, repeat=len(names)):
        batch = [name for name, k in zip(names, counts) for _ in range(k)]
        expected = direct_allows(counts, requirements)
        inherited = group_allows(batch, groups)
        third = list_group_allows(batch, groups)
        if expected != inherited or expected != third:
            return dict(passed=False, counterexample=dict(names=names, requirements=requirements,
                        batch=batch, groups=groups, expected=expected, inherited=inherited, third=third))
        # Direct event replay must agree for this batch too.
        assert inherited == (not validate_trace([batch], [], groups, {}, []))
        checked += 1; legal += expected; forbidden += not expected
    return dict(passed=True, batches=checked, legal=legal, forbidden=forbidden)


def main():
    OUT.mkdir(exist_ok=False)
    tick = time.perf_counter()
    protocol_hash = digest(PROTOCOL)
    cases = []
    totals = Counter()
    # No self-loop binary graphs: a tool's presence already implies itself.
    for n in [2, 3, 4]:
        names = [f'T{i}' for i in range(n)]
        edges = [(i, j) for i in range(n) for j in range(n) if i != j]
        population = Counter()
        for bits in product(range(2), repeat=len(edges)):
            requirements = [[0]*n for _ in names]
            for (i, j), bit in zip(edges, bits): requirements[i][j] = bit
            result = verify_matrix(names, requirements, range(3))
            cases.append(dict(family='binary_graph', tools=n, requirements=requirements, **result))
            if not result['passed']: break
            population.update({k: result[k] for k in ['batches', 'legal', 'forbidden']})
            population['matrices'] += 1
        totals.update(population)
        print(json.dumps(dict(family='binary_graph', tools=n, **population)), flush=True)
        if not cases[-1]['passed']: break
    if all(r['passed'] for r in cases):
        population = Counter()
        for values in product(range(3), repeat=4):
            requirements = [list(values[:2]), list(values[2:])]
            result = verify_matrix(['A','B'], requirements, range(4))
            cases.append(dict(family='multiplicity', tools=2, requirements=requirements, **result))
            if not result['passed']: break
            population.update({k: result[k] for k in ['batches', 'legal', 'forbidden']})
            population['matrices'] += 1
        totals.update(population)
        print(json.dumps(dict(family='multiplicity', tools=2, **population)), flush=True)
    assert digest(PROTOCOL) == protocol_hash
    cards_path = ROOT/'outputs/cctu_trace_json_control_20261128_v1/residual_source_case_audit.json'
    source = next(r for r in json.loads(cards_path.read_text(encoding='utf8')) if r['id']=='183')
    a, b = 'train_speed_analyzer', 'landmark_information_retriever'
    official = source['official_labels']['parallel_groups']
    assert official == [[a,b]]
    encoded = compile_positive_rules([a,b], [[0,1],[0,0]])
    source_demo = []
    for batch in [[],[a],[b],[a,b],[a,a,b],[b,b]]:
        source_demo.append(dict(batch=batch, source_positive_implication=(not batch.count(a) or batch.count(b)>=1),
                                official_fragment=group_allows(batch,official),
                                singleton_alternative=group_allows(batch,encoded)))
    archive = ROOT/'outputs/cctu_feasibility_20261128_v1/source/github_main.zip'
    with zipfile.ZipFile(archive) as z:
        handler = z.read('CCTU-main/utils/constraint_checker/handlers/tool.py')
    result = dict(status='exhaustive_encoding_verified' if all(r['passed'] for r in cases) else 'counterexample_found',
                  totals=dict(totals), source_case_183=source_demo, source_quote=source['source']['messages'][0]['content'].splitlines()[4],
                  source_encoded_groups=encoded, elapsed_cpu_seconds=time.perf_counter()-tick,
                  hashes=dict(protocol=protocol_hash, script=digest(Path(__file__)),
                              inherited_semantics=digest(Path(__file__).with_name('cctu_temporal_semantics.py')),
                              inherited_group_predicate=digest(Path(__file__).with_name('cctu_binding_matrix.py')),
                              source_cards=digest(cards_path), archive=digest(archive),
                              official_handler=hashlib.sha256(handler).hexdigest()),
                  scope='Positive single-member presence triggers with constant target multiplicities in one turn only.',
                  limitations=['Formal exhaustive diagnostics; not language extraction accuracy or independent human adjudication.',
                               'No negation, disjunction, both-required context, per-invocation scaling, round/global budgets or whole-task claims.',
                               'Original natural labels, scores and frozen limitations are retained with a separately documented correction.',
                               'Closure compilation and implication logic are inherited ordinary techniques, not a novelty claim.'])
    if result['status']=='exhaustive_encoding_verified':
        assert totals['matrices'] == 4245 and totals['batches'] == 334836
    (OUT/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    with (OUT/'all_matrices.jsonl').open('x',encoding='utf8') as f:
        for r in cases: f.write(json.dumps(r)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__': main()
