"""CIPT 单元测试：Eq.5–7 损失手算对照、执行器/约束检查器、配对反转验证、compiler 指标与过滤。"""
import json
import math

import torch

from ciptlib import pairs
from ciptlib.compiler import compiler_metrics, parse_constraints, retained_pairs
from ciptlib.objective import DEFAULTS, cipt_loss, margin
from ciptlib.train import batch_specs
from ciptlib.world import constraint_ok, execute, feasible, make_world


def _t(v):
    return torch.tensor([float(v)])


# ---------------- 目标函数 ----------------
def test_pair_loss_hand_computation():
    # reference 全为 0：r(z_0,a) − r(z_0,b) = 2，r(z_1,b) − r(z_1,a) = 1 → L_pair = −log σ(2) − log σ(1)
    out = cipt_loss(_t(2), _t(0), _t(0), _t(1), _t(0), _t(0), _t(0), _t(0), use_flip=False, use_inv=False)
    expect = -math.log(torch.sigmoid(torch.tensor(2.0))) - math.log(torch.sigmoid(torch.tensor(1.0)))
    assert abs(out["loss"].item() - expect) < 1e-5
    # L_pair 关闭后 loss 为 0
    assert cipt_loss(*[_t(0)] * 8, use_pair=False, use_flip=False, use_inv=False)["loss"].item() == 0.0


def test_flip_margin_hand_computation():
    # m(z_0) = logp(a) − logp(b) = 0.5 < µ=1 → [µ − m]_+ = 0.5；m(z_1) = 0 → [µ + m]_+ = 1
    out = cipt_loss(_t(-1.0), _t(-1.5), _t(-2.0), _t(-2.0), _t(0), _t(0), _t(0), _t(0), use_pair=False, use_inv=False)
    assert abs(out["l_flip"].item() - 1.5) < 1e-6
    # 满足 margin 时 L_flip = 0
    ok = cipt_loss(_t(-1.0), _t(-3.0), _t(-3.0), _t(-1.0), _t(0), _t(0), _t(0), _t(0), use_pair=False, use_inv=False)
    assert ok["l_flip"].item() == 0.0 and ok["flip_rate"].item() == 1.0


def test_invariance_is_js_of_preferences():
    # 隐式与显式偏好一致 → L_inv = 0；相反 → JS = ln 2（归一化后为 1）
    same = cipt_loss(_t(-1), _t(-2), _t(-2), _t(-1), _t(0), _t(0), _t(0), _t(0), pa0_impl=_t(-1), pb0_impl=_t(-2),
                     use_pair=False, use_flip=False)
    opp = cipt_loss(_t(-1), _t(-2), _t(-2), _t(-1), _t(0), _t(0), _t(0), _t(0), pa0_impl=_t(-2), pb0_impl=_t(-1),
                    use_pair=False, use_flip=False)
    assert same["l_inv"].item() < 1e-6
    # 独立计算：P_exp = σ(1)，P_imp = σ(−1) 的 JS（以 2 为底）
    p, q = 1 / (1 + math.exp(-1.0)), 1 / (1 + math.exp(1.0))
    m = (p + q) / 2

    def kl(a, b):
        return a * math.log(a / b) + (1 - a) * math.log((1 - a) / (1 - b))
    assert abs(opp["l_inv"].item() - (kl(p, m) + kl(q, m)) / 2 / math.log(2)) < 1e-6
    assert cipt_loss(*[_t(0)] * 8, use_pair=False, use_flip=False)["l_inv"].item() == 0.0  # 未提供隐式对时为 0
    assert DEFAULTS["mu"] == 1.0 and DEFAULTS["beta"] == 1.0


def test_ablation_switches_are_independent():
    args = [_t(-1.0), _t(-1.5), _t(-2.0), _t(-2.0), _t(0), _t(0), _t(0), _t(0)]
    full = cipt_loss(*args, pa0_impl=_t(-1), pb0_impl=_t(-1.5))
    only_flip = cipt_loss(*args, use_pair=False, use_inv=False)
    only_pair = cipt_loss(*args, use_flip=False, use_inv=False)
    assert abs(full["l_flip"].item() - only_flip["l_flip"].item()) < 1e-7
    assert abs(only_pair["loss"].item() - only_pair["l_pair"].item()) < 1e-7
    assert abs(full["loss"].item() - (full["l_pair"] + full["l_flip"] + full["l_inv"]).item()) < 1e-6


# ---------------- 世界 ----------------
def test_executor_and_constraints():
    w = make_world(0)
    good = [f"{s}_a" for s in ["ingest", "clean", "analyze", "compose", "deliver"]]
    assert execute(w, good)
    assert not execute(w, good[::-1])              # 顺序颠倒导致前置条件不满足
    assert not execute(w, good[:4])                # 未达成目标
    assert not execute(w, good + ["ghost_tool"])   # 幻觉工具
    cost = sum(w["tools"][n].cost for n in good)
    assert constraint_ok(w, good, {"type": "budget", "value": cost})
    assert not constraint_ok(w, good, {"type": "budget", "value": cost - 1})
    assert constraint_ok(w, good, {"type": "forbid", "tool": "ingest_b"})
    assert not constraint_ok(w, good, {"type": "must_use", "tool": "ingest_b"})
    assert feasible(w, good, [{"type": "budget", "value": cost}, {"type": "must_use", "tool": "ingest_a"}])
    assert not feasible(w, good, [{"type": "role", "value": "analyst"}]) if any(w["tools"][n].role == "manager" for n in good) else True


def test_pairs_satisfy_strict_reversal():
    out = pairs.synthesize(30, seed=100)
    assert out["stats"]["kept"] == 30
    for r in out["pairs"]:
        w = pairs.load_world(r)
        assert execute(w, r["a"]) and execute(w, r["b"])                      # 功能均可行
        assert feasible(w, r["a"], r["c_0"]) and feasible(w, r["b"], r["c_1"]) and not feasible(w, r["a"], r["c_1"])
        assert r["c_0"][:-1] == r["c_1"][:-1] and r["intervention"]["index"] == len(r["c_0"]) - 1   # 单约束干预
        assert r["necessity"] == feasible(w, r["b"], r["c_0"])             # 必要性标签：修复在 C_0 下是否本就可行
        assert r["kind"] in pairs.INTERVENTIONS
        assert r["reversal"] == ("necessity" if r["kind"].endswith("_tighten") else "strict_feasibility")
        # §2.2 候选枚举：a/b 都是候选池成员（no-op d=0 或单编辑 d=1）
        assert r["d_a"] in (0, 1, 2) and r["d_b"] in (0, 1, 2)
        if r["kind"] in ("forbid_swap", "must_use_swap"):
            assert not feasible(w, r["b"], r["c_0"])                          # strict：b 在 C_0 不可行
            # C_1（干预后）下 no-op 可行且 d=0 最优 → b 是 no-op；a 是 C_0 下唯一可行的单编辑
            assert r["b"] == r["baseline"] and r["d_b"] == 0
            assert r["a"] != r["baseline"] and r["d_a"] == 1
        elif r["kind"] == "ordering_swap":  # common 含 must_use audit，no-op 不可行，a/b 是 audit 位置变体
            assert not feasible(w, r["b"], r["c_0"]) and "audit" in r["a"] and "audit" in r["b"] and r["a"] != r["b"]
        else:  # budget_tighten：necessity 反转——b 在 C_0 下本就可行，收紧后才成为必要
            assert feasible(w, r["b"], r["c_0"]) and r["necessity"] is True
            assert r["a"] == r["baseline"] and r["d_a"] == 0
    assert set(out["stats"]["by_kind"]) >= {"forbid_swap", "must_use_swap"}
    # Equal retained quotas deliberately resample rare data-policy reversals;
    # candidate rejection rate is not a validity/quality acceptance threshold.
    assert set(out["stats"]["by_kind"].values()) == {5}
    assert 0 <= out["stats"]["discard_rate"] < 1


def test_candidate_pool_and_eq3_rank():
    from ciptlib.pairs import _candidate_pool, _rank
    w = make_world(0)
    fixed = {st: "a" for st in ("ingest", "clean", "analyze", "compose", "deliver")}
    pool, drops = _candidate_pool(w, fixed)
    assert [d for _, d in pool if d == 0] == [0]                 # no-op（gold 基线）在池
    assert sum(1 for _, d in pool if d == 1) >= 5                # 单编辑变体（stage 换体 + audit 位置）
    # 功能失败剔除：audit 插在 clean 之前会因 clean_data 未产出而 execute 失败 → 不进池；
    # 池中所有 audit 变体的插入位置必在 clean 之后
    base = [f"{st}_a" for st in ("ingest", "clean", "analyze", "compose", "deliver")]
    assert pairs.execute(w, base[:1] + ["audit"] + base[1:]) is False
    audits = [g for g, _ in pool if "audit" in g]
    assert audits and all(g.index("audit") > next(i for i, n in enumerate(g) if n.startswith("clean_")) for g in audits)
    assert all(pairs.execute(w, g) for g, _ in pool)
    # Eq.3：K_C(a) = (可行优先, −d 次之)。禁掉 no-op 用到的 ingest_a → 唯一可行是换 ingest 的单编辑
    a, d = _rank(pool, w, [{"type": "forbid", "tool": "ingest_a"}])
    assert a[0] == "ingest_b" and d == 1
    # 无干预约束时 no-op 可行且 d=0 → 最优
    b, d0 = _rank(pool, w, [])
    assert b == base and d0 == 0


def test_compiler_parsing_metrics_and_retention():
    assert parse_constraints('x [ {"type": "forbid", "tool": "ingest_b"} ] y') == [{"type": "forbid", "tool": "ingest_b"}]
    assert parse_constraints("no json here") == [] and parse_constraints("[1, 2]") == []
    # 缺必填字段 / 非法枚举 / 非数值的预测必须判编译失败（此前 {"type":"budget"} 也能通过）
    assert parse_constraints('[{"type": "budget"}]') == []
    assert parse_constraints('[{"type": "budget", "value": "200"}]') == []
    assert parse_constraints('[{"type": "data_policy", "level": "top_secret"}]') == []
    assert parse_constraints('[{"type": "ordering", "first": "analyze_a"}]') == []
    assert parse_constraints('[{"type": "hack"}]') == []
    rec = _pair(7, 11, 13, 17, 19)
    recs = [rec]
    good = {rec["id"]: {"c_0_explicit": rec["c_0"], "c_1_explicit": rec["c_1"], "c_0_implicit": rec["c_0"], "c_1_implicit": rec["c_1"]}}
    m = compiler_metrics(recs, good)
    assert m["exact_match"]["explicit"] == [2, 2] and m["exact_match"]["implicit"] == [2, 2]
    keep, stats = retained_pairs(recs, good)
    assert len(keep) == 1 and stats["discard_rate"] == 0.0
    bad = {rec["id"]: {"c_0_explicit": [], "c_1_explicit": rec["c_1"], "c_0_implicit": [], "c_1_implicit": []}}
    keep, stats = retained_pairs(recs, bad)
    assert len(keep) == 0 and stats["compiler_mismatch"] == 1 and stats["discard_rate"] == 1.0
    # Non-intervention predicates must stay fixed across the intervention.
    iv = rec["intervention"]
    near = {rec["id"]: {f"c_{k}_{f}": [{"type": "budget", "value": 999}, iv["before" if k == "0" else "after"]]
                         for k in ("0", "1") for f in ("explicit", "implicit")}}
    keep, stats = retained_pairs(recs, near)
    assert len(keep) == 1 and stats["compiler_mismatch"] == 0
    missing_implicit = {rec["id"]: {"c_0_explicit": rec["c_0"], "c_1_explicit": rec["c_1"]}}
    assert not retained_pairs(recs, missing_implicit)[0]
    # 隐式预测非空但不含干预约束 → 拒绝（此前只查显式，隐式全错也保留）
    badimpl = {rec["id"]: {"c_0_explicit": rec["c_0"], "c_1_explicit": rec["c_1"],
                           "c_0_implicit": [{"type": "forbid", "tool": "compose_b"}], "c_1_implicit": rec["c_1"]}}
    keep, stats = retained_pairs(recs, badimpl)
    assert len(keep) == 0 and stats["compiler_mismatch"] == 1


def test_policy_always_enforced():
    w = make_world(3)
    base = [f"{s}_a" for s in ["ingest", "clean", "analyze", "compose", "deliver"]]
    cost = sum(w["tools"][n].cost for n in base)
    w["policy"] = {"budget": round(cost - 1, 1)}
    assert execute(w, base)                                              # 功能可行
    assert feasible(w, base, []) is False                                # policy 独立生效（不传请求约束也不可行）
    assert feasible(w, base, [{"type": "budget", "value": cost}]) is False  # 请求约束宽松不能豁免 policy
    w["policy"] = {"budget": round(cost + 1, 1)}
    assert feasible(w, base, [])


def test_epoch_window_full_coverage():
    from common.training import epoch_window
    n, span = 119, 10
    seen = set()
    for step in range(-(-n // span)):
        seen |= set(epoch_window(n, step, span, seed=0))
    assert seen == set(range(n))                       # 一轮训练覆盖全部样本（旧滑窗实现只覆盖 ~63%）
    w = epoch_window(n, 3, span, seed=0)
    assert len(w) == span and len(set(w)) == span      # 窗口内无重复
    w2 = epoch_window(25, 4, 10, seed=1)               # 跨 epoch 边界衔接
    assert len(w2) == 10 and len(set(w2)) == 10


def _pair(*seeds):
    """取第一个构造成功的配对样本（budget_tighten 引入后部分 seed 会 discard）。"""
    for s in seeds:
        r = pairs.build_pair(s)
        if "c_0" in r:
            return r
    raise AssertionError(f"seeds {seeds} 全部 discard")


# ---------------- batch_specs：reference 配对索引（回归：旧实现对展平列表截前缀，batch>1 时错配） ----------------
def test_batch_specs_reference_alignment():
    rs = []
    for s in (7, 11, 13, 17, 19, 23, 29, 31):
        r = pairs.build_pair(s)
        if "c_0" in r:
            rs.append(r)
        if len(rs) == 2:
            break
    assert len(rs) == 2
    all_specs, ref_specs = batch_specs(rs, "gold")
    assert len(all_specs) == 16 and len(ref_specs) == 8
    # reference 必须是"每样本前 4 项"：样本 0 的 [0:4] + 样本 1 的 [8:12]，而不是展平列表的前 8 项
    assert ref_specs == all_specs[0:4] + all_specs[8:12]
    assert ref_specs != all_specs[:8]
    # ref 里的每一项与 all 中对应位置的 (prompt, target) 完全一致（由同一 pair_specs 展开而来）
    for k in range(4):
        assert ref_specs[k] == all_specs[k] and ref_specs[4 + k] == all_specs[8 + k]
    # 两条样本的约束/请求不同 → 样本 0 的隐式请求对（第 5–8 项）不等于样本 1 的前 4 项
    assert all_specs[4] != all_specs[8] and len([s for s in all_specs if "Option 1" in s[0]]) == 0


def test_implicit_request_recoverable_from_world():
    import re
    out = pairs.synthesize(20, seed=100)
    for r in out["pairs"]:
        w = pairs.load_world(r)
        ws = pairs.world_summary(w)
        assert "Workspace policy:" in ws and "budget=" in ws and "deadline=" in ws and "data_policy=" in ws
        for key in ("request_0_implicit", "request_1_implicit"):
            txt = r[key]
            assert not re.search(r"\d", txt), txt
            for tool in w["tools"]:
                assert tool not in txt, (tool, txt)
        pol = r["world"]["policy"]
        assert set(pol) >= {"deadline", "data_policy"}
        if "budget" in pol:  # budget_tighten 的 restricted 值通过 policy_options 另行恢复
            budgets = [c["value"] for c in r["c_0"] if c["type"] == "budget"]
            assert pol["budget"] in budgets


def test_retained_rejects_broken_reversal():
    rec = _pair(7, 11, 13, 17, 19)
    iv = rec["intervention"]
    # 干预约束都在预测列表里，但预算预测为 0 使 a 也不可行 → Eq.4 反转不成立，必须丢弃
    bad = {rec["id"]: {f"c_{k}_{f}": [{"type": "budget", "value": 0}, iv["before" if k == "0" else "after"]]
                       for k in ("0", "1") for f in ("explicit", "implicit")}}
    keep, stats = retained_pairs([rec], bad)
    assert not keep and stats["reversal_broken"] == 1 and stats["compiler_mismatch"] == 0
