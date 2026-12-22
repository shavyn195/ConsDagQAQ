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
        assert feasible(w, r["a"], r["c_0"]) and not feasible(w, r["b"], r["c_0"])
        assert feasible(w, r["b"], r["c_1"]) and not feasible(w, r["a"], r["c_1"])   # Eq.4 四条件
        assert r["c_0"][:-1] == r["c_1"][:-1] and r["intervention"]["index"] == len(r["c_0"]) - 1   # 单约束干预
        assert r["necessity"] == feasible(w, r["a"], r["c_1"][:-1])         # 必要性反转标签
        assert r["kind"] in ("forbid_swap", "must_use_swap", "ordering_swap")
    assert set(out["stats"]["by_kind"]) >= {"forbid_swap", "must_use_swap"}
    assert out["stats"]["discard_rate"] < 0.5


def test_compiler_parsing_metrics_and_retention():
    assert parse_constraints('x [ {"type": "forbid", "tool": "ingest_b"} ] y') == [{"type": "forbid", "tool": "ingest_b"}]
    assert parse_constraints("no json here") == [] and parse_constraints("[1, 2]") == []
    rec = pairs.build_pair(7)
    rec = {k: v for k, v in rec.items() if k != "discard"}
    recs = [rec]
    good = {rec["id"]: {"c_0_explicit": rec["c_0"], "c_1_explicit": rec["c_1"], "c_0_implicit": [], "c_1_implicit": []}}
    m = compiler_metrics(recs, good)
    assert m["exact_match"]["explicit"] == [2, 2] and m["exact_match"]["implicit"] == [0, 2]
    keep, stats = retained_pairs(recs, good)
    assert len(keep) == 1 and stats["discard_rate"] == 0.0
    bad = {rec["id"]: {"c_0_explicit": [], "c_1_explicit": rec["c_1"], "c_0_implicit": [], "c_1_implicit": []}}
    keep, stats = retained_pairs(recs, bad)
    assert len(keep) == 0 and stats["compiler_mismatch"] == 1 and stats["discard_rate"] == 1.0


# ---------------- batch_specs：reference 配对索引（回归：旧实现对展平列表截前缀，batch>1 时错配） ----------------
def test_batch_specs_reference_alignment():
    rs = [{k: v for k, v in pairs.build_pair(s).items() if k != "discard"} for s in (7, 11)]
    all_specs, ref_specs = batch_specs(rs, "gold")
    assert len(all_specs) == 12 and len(ref_specs) == 8
    # reference 必须是"每样本前 4 项"：样本 0 的 [0:4] + 样本 1 的 [6:10]，而不是展平列表的前 8 项
    assert ref_specs == all_specs[0:4] + all_specs[6:10]
    assert ref_specs != all_specs[:8]
    # ref 里的每一项与 all 中对应位置的 (prompt, target) 完全一致（由同一 pair_specs 展开而来）
    for k in range(4):
        assert ref_specs[k] == all_specs[k] and ref_specs[4 + k] == all_specs[6 + k]
    # 两条样本的约束不同 → 第 5–6 项（样本 0 的隐式请求对）不等于样本 1 的前 4 项
    assert all_specs[4] != all_specs[6]
