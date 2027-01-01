import math
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from rtmed_signal import PAPER, summarize


def row(c,r,gate=True):
    return dict(hard_ok=gate,chosen=dict(soft=c),rejected=dict(soft=r,verdict=dict(hard=dict(cost=False))),
                delta_v=100,delta_v_norm=0.5)


def test_soft_only_changes_positive_enabled_pairs_at_equal_logits():
    report = summarize([row(1,0),row(.2,.8),row(1,0,False)])
    assert report["soft_active"]==1 and report["violations"]=={"cost":3}
    for name,d in (("raw",100),("normalized",.5)):
        margin=PAPER["gamma"]*math.tanh(PAPER["lam"]*d)
        hard=2/(1+math.exp(-margin))
        assert report[name]["mean_hard_ratio"]==pytest.approx(hard)
        assert report[name]["mean_full_ratio"]==pytest.approx(hard+PAPER["alpha"]/3)


def test_zero_severity_is_not_a_preference_pair():
    with pytest.raises(ValueError,match="Invalid severity"):
        summarize([dict(row(0,0),delta_v_norm=0)])
