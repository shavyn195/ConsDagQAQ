import hashlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import collect_cipt_5090 as mirror


def test_join_resume_overwrite_only_interrupted_tail():
    c = {"steps":3}
    def step(n,grad=1):
        return dict(step=n,loss=0.2,time=3,grad_norm=grad)
    report = mirror.log_summary([(c,[step(1),step(2)]),(c,[step(2,2),step(3,4)])],True)
    assert report == dict(step=3,goal=3,last=step(3,4))
    assert mirror.log_summary([(c,[step(1)])],False)["step"]==1
    for segs in [[(c,[step(1),step(3)])],[(c,[step(1)])],[(c,[step(1),step(2, float("nan")),step(3)])],
                 [(c,[step(1)]),(c,[step(3)])],[(c,[step(1)]),({"steps":2},[step(2)])],
                 [(c,[step(i,0) for i in (1,2,3)])]]:
        with pytest.raises(ValueError):
            mirror.log_summary(segs,True)


def test_all_5090_cipt_markers_match_training_plan():
    import run_5090
    cfg = run_5090.load_device_config(run_5090.CFG)
    jobs = run_5090.build(cfg,["cipt"],[0,1,2],"unused")
    for seed in range(3):
        plan = {name:cmd for _,s,name,cmd in jobs if s==seed and not name.endswith("_prepare")}
        assert set(plan)==set(mirror.TRAIN)|set(mirror.EVAL)
        for name,cmd in plan.items():
            files = run_5090.stage.expected_outputs(name,cmd)
            assert {p.relative_to(mirror.ROOT).as_posix() for p in files} == mirror.stage_files(
                f"{mirror.RUN}/seed{seed}",name)


def test_dataset_digest_is_hex(tmp_path):
    p = tmp_path/"pairs.jsonl"
    p.write_bytes(b"data")
    assert mirror.digest(p)==hashlib.sha256(b"data").hexdigest()
