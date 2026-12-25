import copy
import json
from pathlib import Path
import sys
from unittest.mock import patch

import pytest

from ciptlib.pairs import build_pair, synthesize, load_world
from ciptlib.compiler import compiler_metrics, retained_pairs, compiler_examples, decode_annotation

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys,"path",[str(ROOT/"cipt/scripts"),str(ROOT/"scripts"),*sys.path]):
    import challenge
    from run_reproduction import build_plan
    from run_stage import expected_outputs


def predicted(r):
    r["pred"] = {f"c_{k}_{form}":copy.deepcopy(r[f"c_{k}"]) for k in ("0","1") for form in ("explicit","implicit")}
    r["pred"].update(c_N_unconstrained_valid=True,c_N_unconstrained=[])
    return r


def test_numeric_semantics_and_shared_set():
    r = next(r for r in synthesize(6)["pairs"] if r["kind"]=="must_use_swap")
    predicted(r)
    cs = r["pred"]["c_1_explicit"]
    idx = next(i for i,c in enumerate(cs) if c["type"]=="deadline")
    cs[idx]["value"] = float(cs[idx]["value"])
    preds = {r["id"]:r["pred"]}
    assert compiler_metrics([r],preds)["exact_match"]["explicit"] == [2,2]
    assert len(retained_pairs([r],preds)[0])==1
    cs[idx]["value"] += .25
    assert compiler_metrics([r],preds)["exact_match"]["explicit"] == [1,2]
    assert not retained_pairs([r],preds)[0]


def test_frozen_proposal_and_disjoint_screening():
    r = synthesize(6)["pairs"][0]
    assert build_pair(r["seed"],r["kind"],proposal=r["baseline"]) == r
    for bad in ([],list(reversed(r["baseline"])),["audit"]*5):
        with pytest.raises(ValueError):
            build_pair(0,proposal=bad)
    r["proposal_source"]=challenge.PROTOCOL
    challenge.screen([], [r])
    with pytest.raises(ValueError):
        challenge.screen([r], [r])
    other = dict(r, id="not-original",seed=-999)
    with pytest.raises(ValueError):
        challenge.screen([other],[r])


def test_paraphrases_retain_world_and_evidence():
    for r in synthesize(24)["pairs"]:
        other = challenge.rephrase(r)
        assert {k:v for k,v in r.items() if not k.startswith("request")} == {
               k:v for k,v in other.items() if not k.startswith("request")}
        assert r["request_N"]==other["request_N"]
        for ex,key in zip(compiler_examples([other]),("0_explicit","1_explicit","0_implicit","1_implicit")):
            x=other["request_"+key]
            assert x!=r["request_"+key]
            cs,valid,spans=decode_annotation(ex["target"],x,load_world(r))
            assert valid and cs==r["c_"+key[0]] and len(spans)==len(cs)


def test_verification_budget_and_rule_control_do_not_use_preference_labels():
    rows = [predicted(r) for r in synthesize(60)["pairs"]]
    for r in rows:
        for key in ("a","b","d_a","d_b","intervention"):
            r.pop(key)
    rules = challenge.rule_control(rows)
    assert len(rules)==300 and all(x["success"] for x in rules)
    for k in (1,4):
        scores=challenge.limited_search(rows,k)
        assert len(scores)==300 and max(x["checks"] for x in scores)<=k
        if k==1:
            assert challenge.summarize(scores)["explicit"]["success"]==50
        with pytest.raises(ValueError):
            challenge.summarize(scores + scores[:1])
    r=rows[0]
    r["pred"]["c_0_explicit"]=r["pred"]["c_1_explicit"]
    r["pred"]["c_1_implicit"]=[]
    recs=challenge.summarize(challenge.rule_control([r]))
    assert recs["explicit"]["false_accept"]==1
    assert recs["implicit"]["compile_failure"]==1


def test_optional_matrix_uses_separate_proposals_and_challenge():
    jobs = build_plan("a800",[0,1,2],["cipt"],"vllm","vllm","python",frozen_cipt=True,challenge_worlds=120)
    assert all(expected_outputs(j["name"],j["command"]) for j in jobs)
    assert sum(j["name"]=="cipt_challenge" for j in jobs)==3
    prep = [j["command"] for j in jobs if j["name"].endswith("_prepare")]
    assert len(prep)==2 and all(p[1].endswith("frozen_proposals.py") for p in prep)
    assert prep[0][prep[0].index("--out")+1]!=prep[1][prep[1].index("--out")+1]
    assert [p[p.index("--start")+1] for p in prep]==["1000000","7000000"]
    assert all("compiled_sft_v12_frozen_v1" in str(j["command"]) for j in jobs if "--run-root" in j["command"])
    with pytest.raises(ValueError):
        build_plan("a800",[0],["cipt"],"vllm","vllm",challenge_worlds=13)


def test_joint_limits_recertificate_and_rejection_accounting():
    with patch.object(sys,"path",[str(ROOT/"cipt/scripts"),*sys.path]):
        from coupled import build
    orig=synthesize(120)["pairs"]
    saved=copy.deepcopy(orig)
    kept,stats=build(orig)
    assert orig==saved
    assert 0 < stats["changed_winner"] < len(kept) < len(orig)
    assert len(kept)+sum(stats["discarded"].values())==len(orig)
    from ciptlib.world import feasible
    for r in kept:
        w=load_world(r)
        assert feasible(w,r["baseline"],[])
        assert feasible(w,r["a"],r["c_0"])
        assert not feasible(w,r["a"],r["c_1"])
        assert feasible(w,r["b"],r["c_1"])
        assert feasible(w,r["b"],r["c_0"])==r["necessity"]
        assert r["c_0"][:-1]==r["c_1"][:-1]
    jobs=build_plan("a800",[0,1],["cipt"],"inference","vllm","train",None,True,120,True)
    assert sum(j["name"]=="cipt_coupled_prepare" for j in jobs)==1
    assert sum(j["name"]=="cipt_coupled_audit" for j in jobs)==2
    assert all(expected_outputs(j["name"],j["command"]) for j in jobs)
