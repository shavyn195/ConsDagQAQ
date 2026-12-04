import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / 'scripts/research_followup'))
from audit_cctu_focus import paired


def test_paired_is_id_aligned_and_preserves_type_regressions():
    def row(i, values):
        return dict(id=i, exact=all(values), fields={f: {'exact': v} for f, v in zip(['edges', 'parallel_groups', 'max_calls'], values)})
    before = [row('a', [True, True, False]), row('b', [True, True, True])]
    after = [row('b', [False, False, False]), row('a', [True, True, True])]
    result = paired(before, after, {'a': {}, 'b': {}}, 'exact')
    assert result == dict(wins=['a'], losses=['b'], composite_delta=0, type_deltas={'edges': -1, 'parallel_groups': -1, 'max_calls': 0})
    with pytest.raises(AssertionError):
        paired(before, after[:1], {'a': {}, 'b': {}}, 'exact')
