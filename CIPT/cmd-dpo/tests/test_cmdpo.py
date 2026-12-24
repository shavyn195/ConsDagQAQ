"""CM-DPO 单元测试：损失数值（误差 < 1e-5）、验证器正反例（各 ≥20）、评测指标 golden case。"""
import math
import random

import torch

from cmdpo import dccg, synthesis
from cmdpo.evaluate import _generate_vllm, score_outputs
from cmdpo.objective import PAPER, cm_dpo_loss, sequence_logps, sft_loss
from cmdpo.schema import parse_plan
from cmdpo.synthesis import build_instance, corrupt_over_budget, corrupt_pace, corrupt_time_shift
from cmdpo.verifier import TAU, soft_score, verify_travel


def test_target_pair_generation_returns_exact_verified_pair_count():
    out = synthesis.synthesize(None, seed=41, target_pairs=32)
    assert len(out["pairs"]) == 32
    assert out["stats"]["target_reached"] is True
    assert len({r["id"] for r in out["pairs"]}) == 32
    assert len(out["eval"]) == 8


# ---------------- 目标函数：手工可算 ----------------
def _scalar(v):
    return torch.tensor([v])


def test_dpo_reduces_to_log2_when_delta_is_zero():
    # Δθ = β·[(π_c − ref_c) − (π_r − ref_r)] = 0.1·[(−2+1.5) − (−3+2.5)] = 0
    out = cm_dpo_loss(_scalar(-2.0), _scalar(-3.0), _scalar(-1.5), _scalar(-2.5), _scalar(0.0), _scalar(0.0), _scalar(0.0),
                      use_margin=False, use_soft=False)
    assert abs(out["loss"].item() - math.log(2.0)) < 1e-5
    assert abs(out["l_soft"].item()) < 1e-9


def test_hard_margin_matches_closed_form():
    # Eq.5：L = −log σ(Δθ − γ·tanh(λ·ΔV))，用 math 独立计算对照
    for delta_v in (0.0, 10.0, 50.0, 87.0, 400.0):
        out = cm_dpo_loss(_scalar(-2.0), _scalar(-3.0), _scalar(-1.5), _scalar(-2.5), _scalar(delta_v), _scalar(0.0), _scalar(0.0),
                          use_soft=False)
        z = 0.0 - PAPER["gamma"] * math.tanh(PAPER["lam"] * delta_v)
        expect = math.log(1.0 + math.exp(-z))
        assert abs(out["l_hard"].item() - expect) < 1e-5, (delta_v, out["l_hard"].item(), expect)


def test_margin_amplifies_with_severity():
    losses = [cm_dpo_loss(_scalar(-2.0), _scalar(-3.0), _scalar(-1.5), _scalar(-2.5), _scalar(d), _scalar(0.0), _scalar(0.0),
                          use_soft=False)["loss"].item() for d in (0.0, 10.0, 100.0)]
    assert losses[0] < losses[1] < losses[2]


def test_soft_term_only_when_chosen_improves():
    base = cm_dpo_loss(_scalar(-2.0), _scalar(-3.0), _scalar(-1.5), _scalar(-2.5), _scalar(0.0), _scalar(0.2), _scalar(0.5), use_margin=False)
    better = cm_dpo_loss(_scalar(-2.0), _scalar(-3.0), _scalar(-1.5), _scalar(-2.5), _scalar(0.0), _scalar(0.5), _scalar(0.2), use_margin=False)
    assert abs(base["l_soft"].item()) < 1e-9                       # (S̄w − S̄l)_+ = 0
    assert abs(better["l_soft"].item() - math.log(2.0) * 0.3) < 1e-5  # −log σ(0)·0.3
    assert abs(better["loss"].item() - (math.log(2.0) + 0.3 * math.log(2.0) * 0.3)) < 1e-5  # Eq.7：α·L_soft


def test_soft_gate_blocks_when_chosen_infeasible():
    out = cm_dpo_loss(_scalar(-2.0), _scalar(-3.0), _scalar(-1.5), _scalar(-2.5), _scalar(0.0), _scalar(0.5), _scalar(0.2),
                      hard_ok=_scalar(0.0), use_margin=False)
    assert abs(out["l_soft"].item()) < 1e-9


def test_paper_defaults():
    assert PAPER == {"beta": 0.1, "lam": 0.01, "gamma": 1.5, "alpha": 0.3, "lr_sft": 2e-5, "lr_dpo": 5e-7,
                     "batch": 32, "epochs_sft": 3, "epochs_dpo": 1}


def test_sequence_logps_matches_manual():
    torch.manual_seed(0)
    logits = torch.randn(2, 6, 11)
    labels = torch.tensor([[-100, -100, 2, 3, 4, -100], [-100, 1, 1, 1, 2, 3]])
    mask = torch.tensor([[0, 0, 1, 1, 1, 0], [0, 1, 1, 1, 1, 1]])
    got = sequence_logps(logits, labels, mask)
    lp = torch.log_softmax(logits.float(), -1)
    exp0 = lp[0, 1, 2] + lp[0, 2, 3] + lp[0, 3, 4]
    exp1 = lp[1, 0, 1] + lp[1, 1, 1] + lp[1, 2, 1] + lp[1, 3, 2] + lp[1, 4, 3]
    assert torch.allclose(got, torch.stack([exp0, exp1]), atol=1e-5)
    assert abs(sft_loss(logits, labels, mask).item() - (-(exp0 + exp1) / 8).item()) < 1e-5


# ---------------- 验证器：正反例各 ≥20 ----------------
def _instances(seeds):
    return [i for i in (build_instance(s) for s in seeds) if i]


def test_verifier_positive_cases():
    insts = _instances(range(90000, 90040))
    assert len(insts) >= 20
    for inst in insts:
        v = verify_travel(inst["gold"], inst["profile"], inst["kb"])
        assert v.feasible, (inst["seed"], v.hard, v.raw_severity)


def test_verifier_negative_cases():
    negs = []
    for inst in _instances(range(90100, 90160)):
        rng = random.Random(inst["seed"])
        for fn in (corrupt_over_budget, corrupt_time_shift, corrupt_pace):
            y = fn(inst, rng)
            if y is not None:
                negs.append((inst, y))
    assert len(negs) >= 20
    kinds = set()
    for inst, y in negs:
        v = verify_travel(y, inst["profile"], inst["kb"])
        assert not v.feasible
        kinds |= {k for k, ok in v.hard.items() if not ok}
    assert kinds == {"cost", "time", "pace"}


def test_verifier_hand_made_cases():
    kb = {"cities": ["A", "B", "C"], "home": "A", "flights": {}, "hotels": {}, "restaurants": {}, "activities": {},
          "travel_time": {"A|B": 120, "B|A": 120, "B|C": 60, "C|B": 60, "A|C": 200, "C|A": 200}}
    kb["flights"]["FL_A_B"] = {"from": "A", "to": "B", "price": 100.0, "duration": 150}
    kb["flights"]["FL_B_A"] = {"from": "B", "to": "A", "price": 100.0, "duration": 150}
    kb["hotels"]["HT_B_0"] = {"city": "B", "price": 100.0, "attrs": ["boutique"]}
    kb["activities"]["AT_B_0"] = {"city": "B", "price": 10.0, "attrs": []}
    kb["activities"]["AT_C_0"] = {"city": "C", "price": 10.0, "attrs": []}
    kb["restaurants"]["RS_B_0"] = {"city": "B", "price": 20.0, "attrs": []}

    def plan(items, dest=None):
        return parse_plan("<plan>" + __import__("json").dumps({
            "items": items, "total_stated_cost": 0, "destinations_visited": dest or ["B"]}) + "</plan>")[0]

    def it(type_, day, key, price, start=None, end=None):
        d = {"name": key, "type": type_, "day": day, "stated_price": price, "db_lookup_key": key}
        if start:
            d.update(start_time=start, end_time=end)
        return d

    prof = {"budget": 400.0, "days": 2, "eta": 1}
    good = plan([it("flight", 1, "FL_A_B", 100, "08:00", "10:30"), it("hotel", 1, "HT_B_0", 1),      # stated_price 写错不影响判定
                 it("activity", 1, "AT_B_0", 10, "11:00", "12:00"), it("flight", 2, "FL_B_A", 100, "08:00", "10:30")])
    v = verify_travel(good, prof, kb)
    assert v.feasible and v.true_cost == 310.0                 # 成本用 KB 真值：100+100+10+100
    # 超预算：真值 310 > 300，即使 stated_price 声称 1 也判违反
    over = verify_travel(good, {**prof, "budget": 300.0}, kb)
    assert not over.hard["cost"] and abs(over.raw_severity["cost"] - 10.0) < 1e-9
    assert abs(over.delta["cost"] - min(1.0, 10.0 / TAU["cost"])) < 1e-9
    # 时间：B 的活动 11:00 结束后直接去 C 的活动，gap=60 ≥ travel(B|C)=60 → 合法；提前到 11:30 开始 → 合法（gap=30 < 60）违反
    ok_time = plan([it("activity", 1, "AT_B_0", 10, "10:00", "11:00"), it("activity", 1, "AT_C_0", 10, "12:00", "13:00"),
                    it("flight", 2, "FL_B_A", 100, "08:00", "10:30")])
    bad_time = plan([it("activity", 1, "AT_B_0", 10, "10:00", "11:00"), it("activity", 1, "AT_C_0", 10, "11:30", "12:30"),
                     it("flight", 2, "FL_B_A", 100, "08:00", "10:30")])
    assert verify_travel(ok_time, prof, kb).feasible
    vt = verify_travel(bad_time, prof, kb)
    assert not vt.hard["time"] and abs(vt.raw_severity["time"] - 30.0) < 1e-9   # 60 − 30 = 30 分钟不足
    # pace：η=2 但只访问 B
    vp = verify_travel(good, {**prof, "eta": 2}, kb)
    assert not vp.hard["pace"] and vp.raw_severity["pace"] == 1.0
    # 幻觉实体：KB 中不存在 → 硬约束违反
    ghost = plan([it("hotel", 1, "HT_B_99", 1)])
    assert not verify_travel(ghost, prof, kb).feasible
    # 软约束分：S_attr = 命中属性条目 / 总条目
    assert abs(soft_score(good, ["boutique"], kb) - 0.25) < 1e-9
    # 审计第 1 条反例：日期超窗 / 缺时间 / 无返程 —— 均不得误放行为可行
    day999 = plan([it("activity", 999, "AT_B_0", 10, "10:00", "11:00")])
    assert verify_travel(day999, prof, kb).feasible  # App.12.2 does not check the upper date bound
    v9 = verify_travel(day999, prof, kb, validation="robustness")
    assert not v9.feasible and any("day out of travel window" in r for r in v9.reasons)
    no_time = plan([it("activity", 1, "AT_B_0", 10), it("flight", 2, "FL_B_A", 100, "08:00", "10:30")])
    assert verify_travel(no_time, prof, kb).feasible
    vn = verify_travel(no_time, prof, kb, validation="robustness")
    assert not vn.feasible and not vn.hard["time"] and vn.reasons
    no_return = plan([it("activity", 1, "AT_B_0", 10, "10:00", "11:00")])
    assert verify_travel(no_return, prof, kb).feasible
    vr = verify_travel(no_return, prof, kb, validation="robustness")
    assert not vr.feasible and not vr.hard["time"]


# ---------------- Schema ----------------
def test_schema_strictness():
    ok = '<plan>{"items":[{"name":"x","type":"hotel","day":1,"stated_price":1,"db_lookup_key":"k"}],"total_stated_cost":1,"destinations_visited":["A"]}</plan>'
    assert parse_plan(ok)[0] is not None
    bad = ['no plan here', '<plan>{"items":[],"total_stated_cost":1,"destinations_visited":[]}</plan>',
           ok.replace('"type":"hotel"', '"type":"taxi"'), ok.replace('"day":1', '"day":"1"'),
           ok.replace('"stated_price":1', '"stated_price":"1"'), ok.replace('"db_lookup_key":"k"', '"db_lookup_key":"k","nights":2'),
           ok.replace('"day":1', '"day":1,"start_time":"25:00"'), '<plan>{"items":[{"name":"x","type":"hotel","day":1,"stated_price":1,"db_lookup_key":"k",</plan>']
    for t in bad:
        assert parse_plan(t)[0] is None, t
    text = '<think>check</think>\n' + ok
    assert parse_plan(text)[0] is not None    # plan 块之前允许出现 reasoning trace（SFT 目标格式）
    from cmdpo.schema import strip_trace
    assert strip_trace(text) == ok            # Stage 2 去除 trace 后只剩计划


# ---------------- 评测指标 golden case ----------------
def test_score_outputs_golden():
    insts = _instances(range(90200, 90240))[:3]
    # The fourth plan must violate the budget in its OWN regenerated KB.
    for candidate in _instances(range(90240, 90280)):
        y_l = corrupt_over_budget(candidate, random.Random(0))
        if y_l is not None:
            insts.append(candidate)
            break
    assert len(insts) == 4 and verify_travel(y_l, insts[3]["profile"], insts[3]["kb"]).raw_severity["cost"] > 0
    recs = [{"id": f"eval_{i['seed']}", "profile": i["profile"], "prefs": i["prefs"], "kb": i["kb"]} for i in insts]
    outputs = [insts[0]["gold"].render(), "garbage", "<think>x</think>" + insts[2]["gold"].render(), y_l.render()]
    m = score_outputs(recs, outputs)
    assert m["n"] == 4 and m["pr"] == 0.5 and m["dr"] == 0.75
    assert m["violations"]["cost"] == 1 and m["parse_failure"] == 1
    assert abs(m["soft_mean"] - (soft_score(insts[0]["gold"], insts[0]["prefs"], insts[0]["kb"]) +
                                soft_score(insts[2]["gold"], insts[2]["prefs"], insts[2]["kb"])) / 2) < 1e-9
    assert m["rows"][1]["decoded"] is False and m["rows"][1]["feasible"] is False


def test_in_process_vllm_rejects_unresolved_adapter():
    # Direct evaluate() must fail like the subprocess path rather than silently score the base model.
    try:
        _generate_vllm(None, [], 8, adapter="missing-adapter-for-test")
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("Unresolved adapter silently fell back to base model")


def test_pairs_follow_algorithm1():
    from cmdpo.synthesis import make_pair
    n = 0
    for inst in _instances(range(90300, 90320)):
        for _ in range(3):
            pr = make_pair(inst, random.Random(inst["seed"]))
            if pr is None:
                continue
            n += 1
            wc, err_c = parse_plan(pr["chosen"]["text"])
            wl, err_l = parse_plan(pr["rejected"]["text"])
            assert wc and wl
            assert verify_travel(wc, pr["profile"], inst["kb"]).feasible        # V_hard(y_w)=1
            assert not verify_travel(wl, pr["profile"], inst["kb"]).feasible   # ∃j: V_hard,j(y_l)=0
            assert pr["hard_ok"] is True and pr["delta_v"] > 0
            vl = verify_travel(wl, pr["profile"], inst["kb"], active=pr["profile"].get("active"))
            vl_n = verify_travel(wl, pr["profile"], inst["kb"], severity_mode="normalized", active=pr["profile"].get("active"))
            assert abs(pr["delta_v"] - vl.delta_v) < 1e-9 and abs(pr["delta_v_norm"] - vl_n.delta_v) < 1e-9
    assert n >= 10


def test_negative_pairs_have_consistent_stated_total():
    # 审计第 2 条：编辑后 stated 总价必须与 items 之和一致，否则成为模型可利用的标签捷径
    for inst in _instances(range(90400, 90410)):
        rng = random.Random(inst["seed"])
        gold = inst["gold"]
        assert abs(gold.total_stated_cost - sum(i.stated_price for i in gold.items)) < 1e-6
        for fn in (corrupt_over_budget, corrupt_pace):
            y = fn(inst, rng)
            if y is None:
                continue
            assert abs(y.total_stated_cost - sum(i.stated_price for i in y.items)) < 1e-6
        pair = synthesis.make_pair(inst, rng)
        if pair:
            from cmdpo.verifier import item_location
            for label in ("chosen", "rejected"):
                plan, _ = parse_plan(pair[label]["text"])
                actual = {item_location(it, inst["kb"]) for it in plan.items} - {inst["kb"]["home"]}
                assert set(plan.destinations_visited) == actual
