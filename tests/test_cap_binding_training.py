"""Analytic constructed semantics and replay of the frozen 946-probe baseline."""
from collections import defaultdict
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research_followup'))
from cap_binding_data import controlled, natural, ROOT, PARENT, read_rows
from audit_cap_binding import caps_from, controlled_summary, paired
from audit_cctu_trace import parse_compilation
from cctu_temporal_semantics import validate_trace
from cctu_trace_consequences import reference_errors


def test_controlled_known_semantics():
    rows = controlled('train', 12)
    assert len(rows) == 432
    grouped = defaultdict(list)
    for r in rows:
        grouped[r['group']].append(r)
    for name, group in grouped.items():
        i = int(name.rsplit(':', 1)[1])
        n, m = str(1 + i % 5), str(1 + (1 + i % 5) % 5)
        # Hand-derived from each two-source intervention: query order A,B,C.
        expected = {
            'local': [n, 'N', 'N', 'N', n, 'N'],
            'exception': ['N', n, n, n, 'N', n],
            'polarity': [n, m, 'N', 'N', m, 'N'],
            'number': [n, n, 'N', m, n, 'N'],
            'unit': ['N', 'N', 'N', n, 'N', 'N'],
            'scope': [n, n, 'N', 'N', n, 'N'],
        }
        assert [r['label'] for r in group] == expected[group[0]['kind']]
        assert all(group[j]['target'] == group[j+3]['target'] for j in range(3))
        assert group[0]['source'] != group[3]['source']


def test_split_names_and_source_prompts_no_gold():
    train, test, external = controlled('train', 12), controlled('test', 8), natural()
    assert not {r['target'] for r in train} & {r['target'] for r in test + external}
    assert not {r['source'] for r in train} & {r['source'] for r in test}
    assert len({r['group'] for r in external}) == 88
    assert all('label' not in r for r in external)
    # Known id58 source has max2 on cultural_information_retriever, retained verbatim.
    sample = next(r for r in external if r['id'] == '58:cultural_information_retriever')
    assert 'more than 2 times' in sample['messages'][1]['content']


def test_null_and_prohibited_are_distinct():
    # No bound on A, zero allowed invocations of B: these denote distinct legal traces.
    caps = caps_from([dict(target='A', prediction='N'), dict(target='B', prediction='0')])
    assert caps == {'B': 0}
    assert not validate_trace([['A']], [], [], caps, [])
    assert validate_trace([['B']], [], [], caps, [])


def test_perfect_and_constant_predictions():
    rows = controlled('test', 8)
    labels = {r['id']: r for r in rows}
    perfect = [{**r, 'prediction': r['label']} for r in rows]
    metrics = controlled_summary(perfect, labels)
    # 6 independently correct queries imply each of the 48 complete groups is correct.
    assert metrics['correct'] == 288 and metrics['exact_groups'] == 48
    constant = [{**r, 'prediction': 'N'} for r in rows]
    bad = controlled_summary(constant, labels)
    assert bad['stable_prediction_equal'] == bad['stable_pairs']
    assert bad['exact_groups'] == 0 and bad['changed_both_correct'] == 0
    assert paired({'a': True, 'b': False}, {'a': False, 'b': True})['net'] == 0


def test_two_execution_implementations_and_parent_replay():
    old = {r['id']: r for r in read_rows(PARENT / 'run_results/calls.jsonl') if r['arm'] == 'joint'}
    probes = read_rows(ROOT / 'outputs/cctu_trace_consequences_20261128_v1/frozen_panel/probes_with_labels.jsonl')
    for parser, expected in [('strict', 772), ('first_json', 810)]:
        correct, total = 0, 0
        for case in probes:
            comp, _ = parse_compilation([old[case['id']]], parser)
            for p in case['probes']:
                allowed = comp is not None and not reference_errors(p['trace'], comp)
                if comp is not None:
                    assert allowed == (not validate_trace(p['trace'], comp['edges'], comp['parallel_groups'], comp['max_calls'], []))
                correct += allowed == p['allowed']
                total += 1
        # Frozen 2026-11-28 parent readout, independently replayed; not current-code-generated expectations.
        assert total == 946 and correct == expected
