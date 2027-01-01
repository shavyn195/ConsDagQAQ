from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import collect_rtmed_run as mirror


def test_only_simple_relative_evidence_paths():
    good = "runs/rtx5090_v1/main/rtmed/seed0/cm_dpo/eval_cm_dpo.json"
    assert mirror.safe(good) == good
    for key in ("../x","/root/data","-argument","a;echo","x/.env","x/../z","x\\z","x//z"):
        with pytest.raises(ValueError):
            mirror.safe(key)


def test_unfinished_stage_and_nonfinite_or_dropped_steps():
    rows = [dict(step=i,time=2*i,loss=0.7,grad_norm=0.3) for i in (1,2)]
    assert mirror.check_steps(rows,3,False)["step"] == 2
    assert mirror.check_steps(rows,2,True)["goal"] == 2
    with pytest.raises(ValueError,match="step count"):
        mirror.check_steps(rows,3,True)
    for bad in (dict(loss=float("nan")),dict(grad_norm=float("inf")),dict(step=4)):
        with pytest.raises(ValueError):
            mirror.check_steps([rows[0],dict(rows[1],**bad)],2,True)
    with pytest.raises(ValueError,match="gradient"):
        mirror.check_steps([dict(x,grad_norm=0) for x in rows],2,True)
