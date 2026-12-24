import copy
import json
from pathlib import Path
import random
import sys
from unittest.mock import patch

import pytest

from cmdpo import synthesis
from cmdpo.schema import Plan, PlanItem
from cmdpo.verifier import verify_travel
from common.official_benchmarks import score_samples
from common.released_judges import info_score
from common.tongyi_judge import DeepSeekJudge, CompletionUnavailable, JudgeParseError, cached_complete
from ciptlib.compiler import compiler_examples, decode_annotation, retained_pairs
from ciptlib.pairs import synthesize, load_world, _candidate_pool, planner_context
from ciptlib.edits import canonical_script, apply_edits, script_text
from ciptlib.release import derive
from ciptlib.world import feasible, execute
from ciptlib.paired_metrics import paired_decisions, compare_worlds

ROOT = Path(__file__).resolve().parents[1]


def test_chat_roles_real_payload_and_cache_scope(tmp_path):
    calls = []
    class Response:
        def __enter__(self):
            return self
        def __exit__(self,*a):
            return False
        def read(self):
            return json.dumps({"choices":[{"message":{"content":"YES"}}],
                               "usage":{"prompt_tokens":7,"completion_tokens":1}}).encode()
    def opener(req,timeout):
        calls.append(json.loads(req.data))
        return Response()
    client = DeepSeekJudge(api_key="test",opener=opener)
    for value in ("YES","NO","YES"):
        history = [{"role":"user","content":"q1"},{"role":"assistant","content":value}]
        assert cached_complete(client,"q2",history=history,cache_path=tmp_path/"db")=="YES"
    assert [m["role"] for m in calls[0]["messages"]]==["user","assistant","user"]
    assert client.usage["requests"]==2 and client.usage["cached"]==1 and client.usage["prompt_tokens"]==14
    reasoning = DeepSeekJudge(api_key="test",thinking=True,opener=opener)
    cached_complete(reasoning,"q2",history=history,cache_path=tmp_path/"db")
    assert calls[-1]["thinking"]=={"type":"enabled"} and len(calls)==3
    with patch.object(Response,"read",return_value=b'{"choices":[{"message":{"content":""},"finish_reason":"length"}]}'):
        with pytest.raises(CompletionUnavailable):
            reasoning.complete("truncated")
    assert len(calls)==4


def test_info_multiturn_malformed_turn_does_not_pollute_history():
    calls = []
    class Judge:
        def complete(self,prompt,history):
            calls.append((prompt,history))
            return ["YES","unclear","NO","YES"][len(calls)-1]
    result = info_score({"input":"topic","decomposed_questions":["a","b","c"]},"reply",Judge())
    assert result["criterion_scores"]==[1,0,1]
    assert "reply" in calls[0][0] and calls[1][0]=="b\n" and calls[3][0]=="c\n"
    assert calls[1][1]==calls[2][1] and len(calls[3][1])==4
    assert calls[3][1][3]=={"role":"assistant","content":"NO"}


@pytest.mark.parametrize("name,target", [("complexbench","common.released_judges.complex_score"),
                                         ("cfbench","common.official_benchmarks.cfbench_score"),
                                         ("followbench","common.released_judges.follow_score")])
def test_paper_denominator_applies_to_each_secondary_metric(name,target):
    rows=[{"id":f"x:{i}","benchmark":name,"source":{"scoring_questions":[1,2]}} for i in range(1,6)]
    answers=[{"id":r["id"],"sample":0,"response":"x"} for r in rows]
    good=dict(pass_all=1,n_pass=2,soft=1,CSR=1,PSR=1,ISR=1)
    with patch(target,side_effect=[good]*4+[JudgeParseError()]):
        result=score_samples(rows,answers,1)
    assert result["accuracy"]==1 and result["full_denominator_accuracy"]==.8
    if name=="followbench":
        assert result["followbench_judge_metrics"]=={"HSR":1,"SSR":1,"CSL":None}
        assert result["full_denominator_followbench_judge_metrics"]["CSL"]==4
    if name=="complexbench":
        assert result["complexbench_judge_metrics"]["criterion_accuracy"]==1
        assert result["full_denominator_complexbench_judge_metrics"]["criterion_accuracy"]==.8
    if name=="cfbench":
        assert result["cfbench_metrics"]["CSR"]==1 and result["full_denominator_cfbench_metrics"]["CSR"]==.8


def test_incomplete_judge_round_is_not_zero_and_missing_generation_still_fails():
    row = dict(id="x",benchmark="infobench",source={"decomposed_questions":["q"]})
    with patch("common.released_judges.info_score",side_effect=JudgeParseError()):
        result=score_samples([row],[dict(id="x",sample=0,response="text")],2)
    assert result["sample_valid_n"]==[0,1] and result["sample_accuracy"]==[None,0.]
    assert result["accuracy"] is None and result["DRFR"] is None and result["n_missing"]==1


def test_temporal_verifier_uses_emitted_order_and_integer_currency():
    kb={"activities":{"x":{"price":.1,"city":"X"},"y":{"price":.2,"city":"X"}}}
    items=[PlanItem("x","activity",1,"x",.1,"12:00","13:00"),
           PlanItem("y","activity",1,"y",.2,"09:00","10:00")]
    plan=Plan(items,.3,["X"])
    v=verify_travel(plan,{"budget":.3,"eta":1},kb)
    assert v.hard["cost"] and v.raw_severity["time"]==240
    assert verify_travel(plan,{"budget":1,"eta":1},kb,validation="legacy_sorted_v9").feasible


def test_pace_no_date_or_item_count_shortcut():
    found=0
    for seed in range(40):
        w=synthesis.build_instance(seed)
        if w:
            neg=synthesis.corrupt_pace(w,random.Random(seed))
            if neg:
                assert [x.day for x in neg.items]==[x.day for x in w["gold"].items]
                assert verify_travel(neg,w["profile"],w["kb"]).hard==dict(cost=True,time=True,pace=False)
                found+=1
    assert found>10


def test_release_real_approval_state_and_gold_free_rule_proposal():
    with patch.object(sys,"path",[str(ROOT/"cipt/scripts"),*sys.path]):
        from challenge import rule_control
    records=[derive(r,i) for i,r in enumerate(synthesize(12)["pairs"])]
    for r in records:
        world=load_world(r)
        base=r["baseline"]
        assert feasible(world,base,[])
        assert not feasible(world,base[:-1]+[next(name for name in world["release"]["recipients"] if name!=base[-1])],[])
        cs=[dict(type="release",recipient="staff",clearance="internal",approval=True)]
        assert feasible(world,base[:-1]+["sanitize","approve",base[-1]],cs)
        stale=base[:-1]+["approve","sanitize",base[-1]]
        assert execute(world,stale) and not feasible(world,stale,cs)
        for g,d in _candidate_pool(world,dict(x.rsplit("_",1) for x in base))[0]:
            edit=canonical_script(world,base,g)
            assert len(edit)==d and apply_edits(world,base,edit)==g
        r["pred"]={"c_N_unconstrained":[],"c_N_unconstrained_valid":True}
        for ex,key in zip(compiler_examples([r]),("0_explicit","1_explicit","0_implicit","1_implicit")):
            pred,ok,_=decode_annotation(ex["target"],r["request_"+key],world)
            assert ok and pred==r["c_"+key[0]]
            r["pred"]["c_"+key]=pred
    preds={r["id"]:r["pred"] for r in records}
    assert retained_pairs(records,preds)[0]==records
    fixed=rule_control(records)
    assert all(x["success"] for x in fixed)
    for r in records:
        for k in ("a","b","intervention","d_a","d_b"):
            r.pop(k)
    assert fixed==rule_control(records)


def test_necessity_same_repair_both_sides_is_not_reversal():
    r=next(r for r in synthesize(6)["pairs"] if r["necessity"])
    data=[dict(id=r["id"],form="implicit",which=k,workflow=r["b"],accepted=True,
               success=True,edit_cost=r["d_b"]) for k in ("0","1")]
    old=paired_decisions([r],data,"implicit")
    assert old[r["id"]]["both"] and not old[r["id"]]["minimum_reversal"]
    data[0].update(workflow=r["a"],edit_cost=r["d_a"])
    new=paired_decisions([r],data,"implicit")
    assert compare_worlds(old,new)["necessity"]["minimum_reversal"]["candidate_only"]==1
    with pytest.raises(ValueError):
        paired_decisions([r],data[:1],"implicit")


def test_compiler_failed_annotation_cannot_be_retained():
    r=synthesize(6)["pairs"][0]
    pred={f"c_{i}_{form}":r[f"c_{i}"] for i in range(2) for form in ("implicit","explicit")}
    pred["c_1_implicit_valid"]=False
    assert not retained_pairs([r],{r["id"]:pred})[0]


def test_completion_exhaustion_is_unscored_not_zero():
    from common.released_judges import answer
    from unittest.mock import Mock
    judge = Mock()
    judge.complete.side_effect = CompletionUnavailable("length")
    with pytest.raises(JudgeParseError):
        answer("prompt", judge, int)
    assert judge.complete.call_count == 3
    judge.complete.side_effect = RuntimeError("quota")
    with pytest.raises(RuntimeError, match="quota"):
        answer("prompt", judge, int)
    assert judge.complete.call_count == 4


def test_pending_checkpoint_cannot_be_used_as_a_reference(tmp_path):
    from common.modeling import _resolve_adapter
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "adapter_config.json").write_text("{}")
    assert _resolve_adapter(tmp_path) == adapter
    pending = tmp_path / ".checkpoint-pending"
    pending.mkdir()
    (pending / "READY").touch()
    for path in [tmp_path, adapter]:
        with pytest.raises(RuntimeError, match="producing stage"):
            _resolve_adapter(path)


def test_offline_primary_recovers_failed_rewrite_and_refuses_missing_call(tmp_path):
    from types import SimpleNamespace
    with patch.object(sys, "path", [str(ROOT / "cmd-dpo/scripts"), *sys.path]):
        import prepare_rtmed
        import replay_primary
    client = SimpleNamespace(model="mock", base_url="mock")
    world = synthesis.build_instance(0)
    pair = synthesis.make_pair(world, random.Random(0))
    responses = ["Make a plan.", pair["rejected"]["text"],
                 "<rationale>Fix.</rationale>" + pair["chosen"]["text"], "broken rewrite"]
    with patch("common.tongyi_judge.cached_complete", side_effect=responses):
        result = prepare_rtmed.run(tmp_path, (1,0), client, mode="paired", targets=(1,0))
    assert not result["target_reached"]
    with patch("common.tongyi_judge.cached_complete", side_effect=AssertionError("network")):
        out = tmp_path / "primary"
        assert replay_primary.recover(tmp_path, out, targets=(1,0))["target_reached"]
        assert json.loads((out / "pairs.jsonl").read_text(encoding="utf8"))["edit_kind"] == "minimal"
        raw = tmp_path / "raw/travel/0000000.json"
        row = json.loads(raw.read_text(encoding="utf8"))
        row["calls"] = row["calls"][:2]
        raw.write_text(json.dumps(row), encoding="utf8")
        with pytest.raises(ValueError, match="Missing recorded"):
            replay_primary.recover(tmp_path, tmp_path / "bad", targets=(1,0))
