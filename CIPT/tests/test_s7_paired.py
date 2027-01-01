from pathlib import Path
import sys
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import s7_paired as s


def example(i, feasible, strict, items):
    return dict(id=i,domain="travel",feasible=feasible,strict=strict,items=items)


def test_pairs_preserve_failures_and_strict_disagreements():
    left=[example(0,False,False,None),example(1,True,True,6),example(2,False,False,3)]
    right=[example(0,True,False,4),example(1,False,False,4),example(2,True,True,5)]
    result=s.paired(left,right)
    assert result["feasible"]==dict(both=0,neither=0,cm_only=2,baseline_only=1,delta_pp=100/3)
    assert result["strict"]==dict(both=0,neither=1,cm_only=1,baseline_only=1,delta_pp=0)
    assert result["items_when_both_parsed"]==dict(n=2,mean_change=0,longer=1,shorter=1)


def test_require_same_unique_examples():
    a=example(1,False,False,None)
    b=example(2,False,False,None)
    for left,right in (([a],[b]),([a,a],[a,a]),([a,b],[b,a]),([a,b],[a]),([],[])):
        with pytest.raises(ValueError,match="Unpaired"):
            s.paired(left,right)
    assert s.paired([a],[a])["items_when_both_parsed"]["mean_change"] is None


def test_strict_fallback_and_invalid_response():
    assert s.outcomes([dict(id=1,domain="retail",decoded=False,feasible=False)])==[
        dict(id=1,domain="retail",items=None,feasible=False,strict=False)]
    with pytest.raises(ValueError,match="Unreproducible"):
        s.outcomes([dict(id=2,domain="travel",decoded=True,response="bad")])
