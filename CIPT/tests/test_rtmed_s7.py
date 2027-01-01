from collections import Counter
from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from release_s7 import s,gen,take_prefix
import train_s7_5090 as train
import release_s7 as release
import collect_s7_dual as dual
import json


def test_travel_supplement_range_and_replay():
    assert dual.travel.START >= gen.LOCAL_START+gen.LOCAL_LIMIT
    for domain,seed in (("retail",dual.travel.START),("travel",dual.travel.START-1),
                        ("travel",dual.travel.START+dual.travel.LIMIT)):
        with pytest.raises(ValueError,match="Wrong travel stream"):
            dual.travel.replay({},domain,seed)


def test_travel_prefix_and_tail(monkeypatch,tmp_path):
    monkeypatch.setattr(dual.travel,"ROOT",tmp_path)
    files={}
    for i in range(2):
        name=f"raw/travel/{i:07d}.json"
        path=tmp_path/name
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(str(i))
        files[name]=s.digest(path)
    mark={"travel_local":{"files":dict(list(files.items())[:1])}}
    with pytest.raises(ValueError,match="Wait"):
        release.check_travel_boundary(mark)
    for name in ("progress","complete"):
        (tmp_path/(name+".json")).write_text(json.dumps(dict(counts={"travel":{"accepted":2}},files=files)))
    release.check_travel_boundary(mark)
    path.write_text("changed")
    with pytest.raises(ValueError,match="file changed"):
        release.check_travel_boundary(mark)


def test_original_and_dual_have_identical_filtering():
    import inspect
    assert inspect.getsource(dual.trial)==inspect.getsource(s.trial)
    assert inspect.getsource(dual.review)==inspect.getsource(s.review)


def test_s7_seeds_and_independent_stop():
    for closed in (set(),{"travel"},{"retail"},{"travel","retail"}):
        counts={k:Counter() for k in gen.LIMITS}
        while jobs:=gen.schedule(counts,closed):
            assert len(jobs)<=gen.rt.BATCH
            for d,seed in jobs:
                assert d not in closed and seed==gen.START+counts[d]["n"]
                assert gen.s6.START+gen.s6.LIMITS[d]<=seed<gen.LOCAL_START
                counts[d]["n"]+=1
        assert all(counts[d]["n"]==(0 if d in closed else n) for d,n in gen.LIMITS.items())


def test_invalid_prefix():
    for value in (-1,True,513):
        with pytest.raises(ValueError):
            s.files_for({"retail":{"accepted":value}},{"retail":512})
    assert s.files_for({"retail":{"draft_feasible":1,"accepted":1}},{"retail":512})==[
        "raw/retail/0000000.json","raw/retail/0000001.json"]


def test_s7_domain_quota_preserves_s6_reserve():
    def rows(domain,source,n):
        return [({"id":source+domain+str(i),"domain":domain},None) for i in range(n)]
    old=rows("travel","s6",588)+rows("retail","s6",529)
    new=rows("retail","s7",178)+rows("travel","s7",308)
    result=take_prefix(old,new)
    assert result==old+new[:175]+new[178:]
    with pytest.raises(ValueError,match="Insufficient"):
        take_prefix(old,new[:-1])
    with pytest.raises(ValueError,match="Repeated"):
        take_prefix(old,new[:-1]+[old[0]])


def test_train_only_full_manifest():
    sha={"pairs.jsonl":"1"*64,"sft.jsonl":"2"*64,
         "eval.jsonl":"e9a5f9ce6dd96ac679c8e721429c4b93f7dc36a3ded795d547ae3eea0be9cc0a"}
    meta=dict(generation="dual_qwen_s7_reconciled_1600",target_reached=True,target_pairs=1600,
              target_eval=320,protocol="rtmed_v1",verifier="paper_order_v10",mode="minimal",
              by_domain={"travel":896,"retail":704},sha256=sha,s6_review=gen.S6_REPORT,
              s7_report="b"*64,source_snapshot="d"*64)
    train.validate_release(meta)
    for bad in (dict(target_pairs=1050),dict(target_reached=False),dict(by_domain={"travel":895,"retail":705}),
                dict(s6_review="a"*64),dict(s7_report=""),dict(sha256={**sha,"eval.jsonl":"1"*64})):
        with pytest.raises(ValueError,match="full audited"):
            train.validate_release({**meta,**bad})


def test_isolated_s7_plan():
    cfg=train.matrix.load_device_config(train.matrix.CFG)
    jobs=train.build_plan(cfg,"model")
    assert Counter(seed for root,seed,name,cmd in jobs[2:])=={0:9,1:9,2:9}
    for i,(root,seed,name,cmd) in enumerate(jobs):
        phase="probe" if i<2 else "main"
        assert root==f"runs/rtx5090_v1/{phase}/rtmed_s7_1600/seed{seed}"
        assert cmd[cmd.index("--run-root")+1]==root
        assert cmd[cmd.index("--data")+1]==str(train.DATA)
        assert cmd[cmd.index("--device-config")+1]==train.CONF.as_posix()
        assert ("--steps" in cmd)==(phase=="probe")
        assert all(root in arg for arg in cmd if arg.startswith("runs/"))
        assert not any("rtmed_s6_1050" in arg for arg in cmd)


def test_separate_s7_mirror():
    import collect_rtmed_run as mirror
    previous=mirror.profile()
    assert previous[3:]==("s6","rtmed","run2.log",33)
    assert mirror.profile("c"*64)==(train.DATA,train.LOG.as_posix(),"c"*64,"s7",train.TAG,"run.log",50)
    for bad in ("",previous[2],"../path"):
        with pytest.raises(ValueError,match="digest"):
            mirror.profile(bad)
