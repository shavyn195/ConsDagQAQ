"""CPU certificates for old state-limit cases; keep the original audit intact."""
from collections import Counter
import json
from pathlib import Path
from cctu_binding_matrix import ROOT, digest, read_rows
from cctu_temporal_semantics import prior_requirements, validate_trace
from cctu_trace_consequences import reference_errors


def construct_without_parallel(order, caps, required):
    """One call per tool in topological layers, only for the stated fragment.

    No round/global budgets or tool execution are modeled. A returned witness
    certifies feasibility; failure to construct one is not an UNSAT verdict.
    """
    pending = set(required) | {n for chain in order for n in chain} | set(caps)
    if any(caps.get(n, 1) < 1 for n in pending): return None
    prior = prior_requirements(order)
    trace, seen = [], set()
    while pending:
        layer = sorted(n for n in pending if prior.get(n, set()) <= seen)
        if not layer: return None
        trace.append(layer); seen.update(layer); pending.difference_update(layer)
    return trace


def conflict_certificates(order, parallel):
    """Sufficient first-occurrence contradiction, never a general solver.

    B needs an earlier A, but every permitted group for A contains B.
    The first A would already require an earlier A via same-turn B.
    Hence neither A nor B can occur, independently of per-tool maxima.
    """
    prior = prior_requirements(order)
    result = []
    for b, predecessors in sorted(prior.items()):
        for a in sorted(predecessors):
            options = [g for g in parallel if a in g]
            if options and all(b in g for g in options):
                blocked = {a, b}
                while True:
                    extended = blocked | {n for n, ps in prior.items() if ps & blocked}
                    if extended == blocked: break
                    blocked = extended
                result.append(dict(earlier=a, later=b, all_groups_for_earlier=options,
                                   blocked_by_certificate=sorted(blocked)))
    return result


def main():
    base = ROOT / 'outputs/cctu_temporal_semantics_20261128_v1'
    original = json.loads((base/'audit.json').read_text(encoding='utf8'))
    gold = {r['id']: r for r in read_rows(ROOT/'outputs/cctu_typed_extraction_20261128_v1/frozen_panel/labels.jsonl')}
    records = []
    for r in original['records']:
        names = sorted({n for chain in r['order']+r['parallel'] for n in chain} | set(r['caps']))
        old = r['all_involved_required']; status = old['status']
        trace = old.get('trace'); certificates = []
        if status == 'state_limit':
            assert not r['parallel'], r['id']
            trace = construct_without_parallel(r['order'], r['caps'], names)
            assert trace is not None, r['id']
            status = 'sat_fragment'
        if status == 'sat_fragment':
            assert not validate_trace(trace, r['order'], r['parallel'], r['caps'], names), r['id']
            assert not reference_errors(trace, gold[r['id']]), r['id']
            assert set(names) <= {n for turn in trace for n in turn}
        elif status == 'unsat_fragment':
            certificates = conflict_certificates(r['order'], r['parallel'])
            assert certificates and any(set(c['blocked_by_certificate']) & set(names) for c in certificates), r['id']
        else: raise AssertionError((r['id'], status))
        records.append(dict(id=r['id'], original_status=old['status'], status=status,
                            trace=trace, certificates=certificates,
                            total_calls=None if trace is None else sum(map(len,trace))))
    result = dict(scope='All-involved-required diagnostic of only prior-turn order, symmetric parallel and cumulative per-tool maxima. Not complete task feasibility.',
                  source_sha256=digest(base/'audit.json'), script_sha256=digest(Path(__file__)),
                  original_statuses=original['joint_statuses'],
                  certified_statuses=dict(Counter(r['status'] for r in records)), records=records,
                  caveat='The 64 and 190 witnesses each call 11 tools, exceeding their separate global 10-call budget, intentionally outside this fragment. They are NOT complete workflow solutions.')
    assert len(records) == 88 and result['certified_statuses'] == {'sat_fragment':86,'unsat_fragment':2}
    (base/'supplementary_certificates.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:result[k] for k in ['original_statuses','certified_statuses','caveat']},ensure_ascii=False))


if __name__ == '__main__': main()
