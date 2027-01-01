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
    assert result["feasible_transitions"]==dict(pass_to_unparsed=0,unparsed_to_pass=1,
                                                net_passes_when_both_parsed=0)
    assert result["strict_transitions"]["unparsed_to_pass"]==0
    assert s.paired(right,left)["feasible_transitions"]["pass_to_unparsed"]==1
    with pytest.raises(ValueError,match="Unparsed response"):
        s.paired([example(1,True,False,None)],[example(1,False,False,1)])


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


def test_panel_keeps_seeds_paired_and_domain_counts_fixed():
    assert s.full_panel({}) is None
    # Travel wins swap across seeds, retail always loses. The full-panel mean
    # is fixed by the domain counts. Independent seed draws would add noise.
    def rows(a, b):
        return [example(0,a,False,None), example(1,b,False,2),
                dict(example(2,False,False,3), domain="retail")]
    data = {seed: {arm: rows(False,False) for arm in s.BASELINES}
            for seed in ("seed0","seed1","seed2")}
    for seed in data:
        data[seed]["sft"][2]["feasible"] = True
    data["seed0"]["cm_dpo"] = rows(True,False)
    data["seed1"]["cm_dpo"] = rows(False,True)
    assert s.full_panel(data) is None
    data["seed2"]["cm_dpo"] = rows(False,False)
    panel = s.full_panel(data)
    assert panel["worlds_by_domain"] == {"travel":2,"retail":1}
    result = panel["cm_dpo_vs"]["feasible"]["sft"]
    assert result["mean_delta_pp"] == pytest.approx(-100/9)
    assert result["conditional_world_interval95_pp"] == pytest.approx([-100/9]*2)
    assert result["seed_sd_pp"] > 0
    assert panel["cm_dpo_vs"]["strict"]["sft"]["mean_delta_pp"] == 0
    for group in data["seed1"].values():
        group.reverse()
    with pytest.raises(ValueError, match="Unpaired panel"):
        s.full_panel(data)


def test_reject_mislabeled_margin_or_cross_seed_adapter(tmp_path):
    import hashlib
    import json
    folder=tmp_path/"objects"
    folder.mkdir()
    files={}
    inputs={"sft.jsonl":"a","pairs.jsonl":"b"}
    root="runs/rtx5090_v1/main/rtmed_s7_1600/seed1"
    def save(arm,options):
        source="sft.jsonl" if arm=="sft" else "pairs.jsonl"
        raw=json.dumps(dict(seed=1,config={},protocol="s7",
                            data=[dict(name=source,sha256=inputs[source])],**options)).encode()
        sha=hashlib.sha256(raw).hexdigest()
        (folder/sha).write_bytes(raw)
        files[f"{root}/{arm}/experiment.identity.json"]=sha
    save("sft",{})
    opts=dict(severity="normalized",margin=True,soft=True,sft=[])
    for name in ("adapter_config.json","adapter_model.safetensors"):
        files[f"{root}/sft/adapter/{name}"]="expected"
        opts["sft"].append(dict(name=name,sha256="expected"))
    def verify():
        save("cm_dpo",opts)
        s.verify_arm(tmp_path/"snapshot.json",files,"seed1","cm_dpo",inputs)
    verify()
    opts["severity"]="raw"
    with pytest.raises(ValueError,match="Ablation"):
        verify()
    opts["severity"]="normalized"
    opts["sft"][1]["sha256"]="different"
    with pytest.raises(ValueError,match="initialization"):
        verify()
