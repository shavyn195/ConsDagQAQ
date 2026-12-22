"""CC-OPD 单元测试：reward shaping 手算对照、LOO prompt 构造、PPO 损失、GRPO 优势、HIR 验证器。"""
import math
from pathlib import Path

import torch

from ccopd.hir import build_cf_instruction, load_hir, render_instruction
from ccopd.ppo import _cut_at_eos
from ccopd.reward import PAPER, cc_opd_reward, grpo_advantages, loo_delta, ppo_policy_loss
from ccopd.verifier import verify_response

RAW = Path(__file__).resolve().parents[2] / "data" / "raw" / "cc_opd" / "hir" / "HIR_trainv1.jsonl"


def test_loo_delta_matches_hand_computation():
    full = torch.tensor([-1.0, -2.0])
    cf = [torch.tensor([-1.5, -2.2]), torch.tensor([-0.8, -1.9])]
    d = loo_delta(full, cf)
    # δ(t) = [(−1+1.5)+(−1+0.8), (−2+2.2)+(−2+1.9)] = [0.3, 0.1]
    assert torch.allclose(d, torch.tensor([0.3, 0.1]), atol=1e-6)


def test_rollout_cuts_at_eos():
    # 提前 EOS 的样本：其后的 padding 不得进训练（mask 按 response_ids 全一构造，截断必须在 rollout 处完成）
    assert _cut_at_eos([5, 6, 0, 0, 0], eos_id=0) == [5, 6, 0]   # 含 EOS 本身
    assert _cut_at_eos([5, 6], eos_id=0) == [5, 6]                # 未停止（达到 max_new）：整段保留
    assert _cut_at_eos([0], eos_id=0) == [0]                      # 第一个 token 就是 EOS
    assert _cut_at_eos([3, 0, 4, 0], eos_id=0) == [3, 0]          # 只看首个 EOS


def test_asymmetric_clip_matches_hand_computation():
    # Table 5 teacher 的非对称 clip（0.2/0.27）：ratio=1.3 超过上界 1.27 → 截到 1.27（对称 0.2 时截到 1.2）
    new_lp, old_lp = math.log(1.3), torch.zeros(1)
    o = ppo_policy_loss(torch.tensor([new_lp]), old_lp, torch.ones(1), torch.ones(1),
                        clip_low=0.2, clip_high=0.27, clip_ratio_c=0.0)
    assert abs(o["loss"].item() - (-1.27)) < 1e-6
    o_sym = ppo_policy_loss(torch.tensor([new_lp]), old_lp, torch.ones(1), torch.ones(1), clip_ratio_c=0.0)
    assert abs(o_sym["loss"].item() - (-1.2)) < 1e-6
    # ratio=0.75 低于下界 0.8：adv>0 时取 max(−0.75, −0.8) = −0.75（不裁剪），与对称 clip 相同
    o_lo = ppo_policy_loss(torch.tensor([math.log(0.75)]), old_lp, torch.ones(1), torch.ones(1),
                           clip_low=0.2, clip_high=0.27, clip_ratio_c=0.0)
    assert abs(o_lo["loss"].item() - (-0.75)) < 1e-6


def test_reward_shaping_matches_hand_computation():
    student = torch.tensor([-1.0, -2.0])
    teacher = torch.tensor([-1.5, -2.5])
    delta = torch.tensor([0.3, 12.0])  # 第二个被裁剪到 c=5
    mask = torch.ones(2)
    r = cc_opd_reward(student, teacher, delta, mask)
    # kl = s − t = [0.5, 0.5]；bonus = 2·[0.3, 5] = [0.6, 10]；r = −kl + bonus = [0.1, 9.5]
    assert torch.allclose(r["rewards"], torch.tensor([0.1, 9.5]), atol=1e-6)
    assert torch.allclose(r["advantages"], r["rewards"])
    off = cc_opd_reward(student, teacher, delta, mask, enabled=False)
    assert torch.allclose(off["rewards"], torch.tensor([-0.5, -0.5]), atol=1e-6)   # vanilla OPD


def test_zero_delta_reduces_to_opd_and_bound():
    s, t = torch.tensor([-1.0, -2.0, -3.0]), torch.tensor([-1.2, -1.8, -3.3])
    mask = torch.ones(3)
    r0 = cc_opd_reward(s, t, torch.zeros(3), mask)
    assert torch.allclose(r0["rewards"], -(s - t), atol=1e-7)                      # §3.2：δ=0 严格退化为 OPD
    rmax = cc_opd_reward(s, t, torch.full((3,), 100.0), mask)
    assert torch.allclose(rmax["bonus"], torch.full((3,), PAPER["lam"] * PAPER["c"]))  # 每 token 上界 λc
    assert PAPER["lam"] == 2.0 and PAPER["c"] == 5.0 and PAPER["clip_ratio"] == 0.2 and PAPER["lr"] == 2e-6


def test_ppo_loss_reference():
    mask = torch.ones(1)
    # ratio=1 → loss = −A
    o = ppo_policy_loss(torch.tensor([0.0]), torch.tensor([0.0]), torch.tensor([1.0]), mask)
    assert abs(o["loss"].item() + 1.0) < 1e-6
    # A>0 且 ratio=e → 被 clip 到 1.2：loss = −1.2
    o = ppo_policy_loss(torch.tensor([1.0]), torch.tensor([0.0]), torch.tensor([1.0]), mask)
    assert abs(o["loss"].item() + 1.2) < 1e-6
    # A<0 且 ratio=e（未触发 dual clip）：loss = max(e, 1.2)
    o = ppo_policy_loss(torch.tensor([1.0]), torch.tensor([0.0]), torch.tensor([-1.0]), mask)
    assert abs(o["loss"].item() - math.e) < 1e-5
    # A<0 且 ratio=e^5 > c=3：dual clip 把 loss 限到 3
    o = ppo_policy_loss(torch.tensor([5.0]), torch.tensor([0.0]), torch.tensor([-1.0]), mask)
    assert abs(o["loss"].item() - 3.0) < 1e-5


def test_grpo_group_normalisation():
    adv = grpo_advantages(torch.tensor([1.0, 0.0, 1.0, 0.0]), [0, 0, 1, 1], None)
    assert torch.allclose(adv, torch.tensor([1.0, -1.0, 1.0, -1.0]), atol=1e-6)


def test_instruction_rendering_and_loo():
    inst = render_instruction("Write a poem.", ["Use no commas.", "End with the word cat."])
    assert inst == "Write a poem.\n\nConstraints:\n- Use no commas.\n- End with the word cat."
    cf = build_cf_instruction(inst, ["Use no commas.", "End with the word cat."], 0)
    assert "Use no commas" not in cf and "End with the word cat." in cf
    # 与官方 inline_remove 一致：被删约束的项目符号 "-" 保留
    assert build_cf_instruction(inst, ["Use no commas.", "End with the word cat."], 0) == "Write a poem.\n\nConstraints:\n-\n- End with the word cat."
    try:
        build_cf_instruction(inst, ["Not present"], 0)
        assert False
    except ValueError:
        pass


def test_hir_rows_roundtrip():
    if not RAW.exists():
        return
    rows = load_hir(RAW, limit=200)
    assert len(rows) == 200
    for r in rows[:50]:
        for i, c in enumerate(r["criteria"]):
            cf = build_cf_instruction(r["prompt"], r["criteria"], i)
            assert c not in cf, (r["id"], i)
            assert r["prompt"].split("\n\nConstraints:\n")[0] in cf
    assert {r["kind"] for r in rows} <= {"ifeval_like", "constraint_table", "llm_checker"}


def test_ifeval_verifier():
    gt = {"instruction_id_list": ["keywords:existence"], "kwargs": [{"keywords": ["forest"]}]}
    assert verify_response("I walked through the forest.", gt, "ifeval_like") == 1.0
    assert verify_response("I walked home.", gt, "ifeval_like") == 0.0
    assert verify_response("x", {"checker": "llm"}, "llm_checker") is None
