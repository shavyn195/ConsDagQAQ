"""CC-OPD reward 与 PPO 损失（论文 Eq.2–7；Alg.1）。纯 torch，逐行对应官方
code/verl/trainer/ppo/core_algos.py::compute_opd_advantage 的语义：
    kl_t     = (log π_θ(y_t|h_t) − log P_T(y_t|h_t)) · mask          Eq.2
    δ_t      = Σ_i [ℓ(C;t) − ℓ(C\\{c_i};t)]                          Eq.4–5（已按 constraint 聚合）
    δ̂_t      = clip(δ_t, −c, +c)                                    Eq.6
    r_t      = −kl_t + λ·δ̂_t·mask                                    Eq.7
    A_t      = r_t · mask（无 critic、无 GAE、不做白化）
"""
from __future__ import annotations

import torch
import torch.nn.functional as F

PAPER = {"lam": 2.0, "c": 5.0, "rho": 1.0, "clip_ratio": 0.2, "clip_ratio_c": 3.0,
         "lr": 2e-6, "weight_decay": 0.01, "prompts_per_step": 128, "rollouts_per_prompt": 8,
         "mini_batch": 128, "max_prompt_len": 2048, "max_response_len": 1024, "verl_steps": 1500}


def loo_delta(full_lp: torch.Tensor, cf_lp: list[torch.Tensor]) -> torch.Tensor:
    """δ(t) = Σ_i (ℓ(C;t) − ℓ(C\\{c_i};t))，逐 token 张量 [T]（批量时按样本逐条调用）。"""
    d = torch.zeros_like(full_lp)
    for lp in cf_lp:
        d = d + (full_lp - lp)
    return d


def cc_opd_reward(student_lp: torch.Tensor, teacher_full_lp: torch.Tensor, delta_raw: torch.Tensor, mask: torch.Tensor, *,
                  lam: float = PAPER["lam"], c: float = PAPER["c"], enabled: bool = True) -> dict:
    """返回 token 级 reward 与 advantage（二者相同）。enabled=False 即 vanilla sampled-token OPD。"""
    kl = (student_lp - teacher_full_lp) * mask
    bonus = torch.zeros_like(kl)
    if enabled:
        bonus = lam * torch.clamp(delta_raw, -c, c) * mask
    rewards = -kl + bonus
    return {"rewards": rewards, "advantages": rewards * mask, "kl": kl, "bonus": bonus}


def ppo_policy_loss(new_lp: torch.Tensor, old_lp: torch.Tensor, advantages: torch.Tensor, mask: torch.Tensor, *,
                    clip_ratio: float = PAPER["clip_ratio"], clip_ratio_c: float = PAPER["clip_ratio_c"],
                    clip_low: float | None = None, clip_high: float | None = None) -> dict:
    """标准 ratio-clipped PPO（ε=0.2）+ verl 的 dual-clip（A<0 时 loss 不超过 c·|A|）。
    clip_low / clip_high 支持 Table 5 teacher 的非对称 clip（0.2/0.27）；缺省均为对称 clip_ratio。"""
    lo = 1 - (clip_low if clip_low is not None else clip_ratio)
    hi = 1 + (clip_high if clip_high is not None else clip_ratio)
    ratio = torch.exp(new_lp - old_lp)
    a = advantages
    pg = -a * ratio
    pg2 = -a * torch.clamp(ratio, lo, hi)
    loss = torch.maximum(pg, pg2)
    if clip_ratio_c > 0:
        loss = torch.where(a < 0, torch.minimum(loss, -a * clip_ratio_c), loss)
    denom = mask.sum().clamp_min(1)
    return {"loss": (loss * mask).sum() / denom,
            "clipfrac": ((((ratio < lo) | (ratio > hi)) & mask.bool()).float().sum() / denom),
            "ratio_mean": (ratio * mask).sum() / denom}


def grpo_advantages(rewards: torch.Tensor, group_ids: list[int], mask: torch.Tensor) -> torch.Tensor:
    """GRPO：组内 mean/std 归一化（Table 5：per-group mean and std，无 KL、无 reward whitening）。"""
    out = torch.zeros_like(rewards)
    for g in sorted(set(group_ids)):
        idx = [i for i, x in enumerate(group_ids) if x == g]
        r = rewards[idx]
        out[idx] = (r - r.mean()) / r.std(unbiased=False).clamp_min(1e-6)
    return out


def topk_reverse_kl(student_logits, teacher_logits, alpha=0.0):
    """Per-position KL(q || (1-alpha)*p + alpha*q), both on teacher support."""
    if not 0 <= alpha < 1 or student_logits.shape != teacher_logits.shape:
        raise ValueError("Invalid teacher support or skew")
    log_q = F.log_softmax(student_logits.float(), dim=-1)
    log_p = F.log_softmax(teacher_logits.detach().float(), dim=-1)
    if alpha:
        import math
        log_p = torch.logaddexp(log_p + math.log1p(-alpha), log_q + math.log(alpha))
    return (log_q.exp() * (log_q - log_p)).sum(-1)
