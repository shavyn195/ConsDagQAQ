"""Known schedule invariants, train-only guard, and inverse-permutation identity."""
from collections import Counter
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research_followup'))
from contribution1_balanced_schedule import category, schedule, before_trainer_shuffle


def fixture():
    # Twelve samples, three optimizer batches: 4 N, 3 resource, 5 nonresource.
    # Thus every batch must contain N/R/nonresource, with extras N once and NR twice.
    rows = {}
    for c, count in (('none', 4), ('resource', 3), ('nonresource', 5)):
        for i in range(count):
            rows[f'{c}-{i}'] = dict(subset='train', gold={'constraints': [] if c == 'none' else [
                {'type': 'budget' if c == 'resource' else 'privacy'}]})
    return rows


def test_coverage_and_identity():
    rows = fixture()
    for seed in (42, 43):
        ids = list(rows)
        shuffled = list(ids)
        random.Random(seed).shuffle(shuffled)
        got = schedule(ids, rows, seed, True)
        assert Counter(got) == Counter(ids)
        assert all(set(category(rows[s]) for s in got[i:i+4]) == {'none', 'resource', 'nonresource'} for i in range(0, 12, 4))
        for c in ('none', 'resource', 'nonresource'):
            assert [s for s in got if category(rows[s]) == c] == [s for s in shuffled if category(rows[s]) == c]
        examples = [dict(sample_id=s, payload=i) for i, s in enumerate(ids)]
        assert before_trainer_shuffle(examples, shuffled, seed) == examples
        prepared = before_trainer_shuffle(examples, got, seed)
        random.Random(seed).shuffle(prepared)
        assert [e['sample_id'] for e in prepared] == got
        assert all(e == examples[ids.index(e['sample_id'])] for e in prepared)


def test_reject_dev():
    rows = fixture()
    rows[next(iter(rows))]['subset'] = 'dev'
    try:
        schedule(list(rows), rows, 42, True)
    except AssertionError:
        return
    raise AssertionError('Evaluation data accepted into training schedule')


def test_impossible_coverage():
    rows = fixture()
    rows['resource-0']['gold']['constraints'] = []
    try:
        schedule(list(rows), rows, 42, True)
    except AssertionError:
        return
    raise AssertionError('Insufficient category count should fail, not duplicate samples')
