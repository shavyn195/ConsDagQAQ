import hashlib
import json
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


def test_raw_prediction_checks_retain_abstentions_and_reject_tampering():
    from ciptlib.compiler import compiler_examples, decode_annotation
    from ciptlib.pairs import synthesize, load_world
    rows = synthesize(1)["pairs"]
    row = rows[0]
    pred = {}
    for example, req in zip(compiler_examples(rows), ("0_explicit","1_explicit","0_implicit","1_implicit","N")):
        key = "c_"+("N_unconstrained" if req=="N" else req)
        raw = "invalid" if req=="1_explicit" else example["target"]
        pred[key+"_raw"] = raw
        pred[key],pred[key+"_valid"],pred[key+"_evidence"] = decode_annotation(
            raw,row["request_"+req],load_world(row))
    assert not pred["c_1_explicit_valid"] and pred["c_N_unconstrained_valid"]
    mirror.verify_annotations(rows,{row["id"]:pred})
    pred["c_1_explicit_valid"] = True
    with pytest.raises(ValueError,match="Raw prediction mismatch"):
        mirror.verify_annotations(rows,{row["id"]:pred})


def test_incomplete_cache_does_not_silently_skip_first_shard():
    root = "runs/seed0"
    key = hashlib.sha256(json.dumps([dict(name="pairs.jsonl",sha256=mirror.SHA)],
                                    sort_keys=True).encode()).hexdigest()
    names = {f"{root}/compiler_shards/{key}/00000128.json"}
    with pytest.raises(ValueError,match="Missing prediction shard"):
        mirror.replay_shards(root,names,None,[{}]*256)
