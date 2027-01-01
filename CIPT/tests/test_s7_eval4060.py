import hashlib
import json
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import s7_eval4060 as e
import s7_wording as w


def test_paraphrase_changes_only_user_turn():
    rows = []
    for key, texts in w.VARIANTS.items():
        travel = "{span}" in texts[0]
        for i in range(len(texts)):
            rows.append(dict(id=f"{key}{i}",domain="travel" if travel else "retail",
                             query=key+" a four-day trip with a focus on food" if travel else key+" items",
                             prefs=["food"],kb={"a":"b"},system_prompt="locked"))
    pairs=w.select(rows)
    assert pairs==w.select(rows[::-1])
    for a,b in pairs:
        assert a["query"]!=b["query"] and a==dict(b,query=a["query"])
        if a["domain"]=="travel":
            assert "four-day" in b["query"] and "food" in b["query"]


def test_paired_metrics_keep_failures_and_check_alignment():
    a,b=[[dict(id=i,domain="travel",feasible=f) for i,f in enumerate(fs)]
         for fs in ([True,True,False,False],[False,False,True,False])]
    metrics=e.paired(a,b)["all"]
    assert metrics==dict(n=4,both=0,neither=1,left_only=2,right_only=1,delta_right_minus_left=-.25)
    with pytest.raises(ValueError):
        e.paired(a,b[::-1])


def test_only_main_verified_final_adapter(tmp_path):
    stage="main/seed0/cmdpo_sft"
    snap=dict(manifest=e.MANIFEST,done=["probe/seed0/cmdpo_sft"],training={},files={})
    path=tmp_path/"snapshot.json"
    e.write(path,snap)
    assert e.adapter_files(path,0,"sft") is None
    snap["done"].append(stage)
    snap["training"][stage]=dict(step=148,goal=150)
    e.write(path,snap)
    with pytest.raises(ValueError,match="Partial"):
        e.adapter_files(path,0,"sft")
    snap["training"][stage]["step"]=150
    (tmp_path/"objects").mkdir()
    for name,data in [("adapter_config.json",json.dumps(dict(peft_type="LORA",r=16,
                      base_model_name_or_path=e.MODEL.name)).encode()),("adapter_model.safetensors",b"weights")]:
        sha=hashlib.sha256(data).hexdigest()
        (tmp_path/"objects"/sha).write_bytes(data)
        snap["files"]["runs/rtx5090_v1/main/rtmed_s7_1600/seed0/sft/adapter/"+name]=sha
    e.write(path,snap)
    assert len(e.adapter_files(path,0,"sft"))==2
    (tmp_path/"objects"/sha).write_bytes(b"bad")
    with pytest.raises(ValueError,match="Damaged"):
        e.adapter_files(path,0,"sft")


def test_resume_and_replay(tmp_path,monkeypatch):
    pair=tuple(dict(query=q,id="x",domain="travel",system_prompt="fixed") for q in ("old","new"))
    e.anchor([pair],tmp_path)
    with pytest.raises(ValueError,match="design"):
        e.anchor([pair[::-1]],tmp_path)
    folder=tmp_path/"test"
    folder.mkdir()
    out=dict(id="x",original="invalid",rewrite="invalid",tokens=[1,1])
    e.write(folder/"pair-00.json",out)
    monkeypatch.setattr(e,"load",lambda *args: pytest.fail("should resume offline"))
    e.run_arm(folder,[pair],dict(run=1),None)
    report=e.read(folder/"result.json")["summary"]
    assert report["rewrite"]["parse_failure"]==1 and report["original_vs_rewrite"]["all"]["neither"]==1
    e.run_arm(folder,[pair],dict(run=1),None)
    e.write(folder/"pair-00.json",dict(out,original="changed"))
    with pytest.raises(ValueError,match="Changed"):
        e.run_arm(folder,[pair],dict(run=1),None)
