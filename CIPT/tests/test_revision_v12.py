import io
import hashlib
from unittest.mock import patch
import pytest

from cmdpo import synthesis
from cmdpo.verifier import verify_travel
from cmdpo.evaluate import score_outputs
from ciptlib.pairs import _rank, optimal_workflows
from common.planning_benchmarks import block_objects
from common.provenance import file_sha256


def test_sha310():
    raw = b"hello"*350000
    with patch.object(hashlib,"file_digest",None,create=True):
        assert file_sha256(io.BytesIO(raw)).digest()==hashlib.sha256(raw).digest()


def test_unspecified_and_empty_not_equivalent():
    w = synthesis.build_instance(0)
    for active in ([],["cost","cost"],["unknown"]):
        with pytest.raises(ValueError):
            verify_travel(w["gold"],w["profile"],w["kb"],active=active)


def test_exact_budget_tiers():
    seen = False
    for seed in range(32):
        w = synthesis.build_instance(seed)
        if not w:
            continue
        any_swaps = synthesis._swaps_over_budget(w,"any")
        by_tier = [synthesis._swaps_over_budget(w,t) for t in ("near","mid","large")]
        flat = [tuple(x) for group in by_tier for x in group]
        assert len(set(flat)) == len(flat)
        seen |= bool(any_swaps) and not all(by_tier)
    assert seen


def test_rank_is_invariant_to_enumeration_and_excludes_infeasible():
    pool = [(["z"],1),(["b"],1),(["a"],0)]
    with patch("ciptlib.pairs.feasible", side_effect=lambda w,g,c:g!=["a"]):
        assert _rank(pool,{},[]) == _rank(pool[::-1],{},[]) == (["b"],1)
        assert len(optimal_workflows(pool,{},[])) == 2
        assert _rank([(["a"],0)],{},[]) is None


def test_typed_declaration_and_unscored_violation_counts():
    assert block_objects("(:objects a b - block ; comment\n c - block)") == ["a","b","c"]
    result=score_outputs([dict(id="q")],["nonsense"])
    assert result["all_failures"]==result["parse_failure"]==1
    assert result["violations_checked"]==result["parsed_infeasible"]==0
