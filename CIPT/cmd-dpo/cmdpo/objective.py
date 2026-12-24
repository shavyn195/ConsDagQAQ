"""CM-DPO 目标函数（论文 §5, Eq.5–7；Alg.2）。纯 torch，无任何硬件假设。

    m_c   = tanh(λ · ΔV(y_l))                                  (§5.1)
    Δθ    = β_d · [(log π_θ(y_w) − log π_ref(y_w)) − (log π_θ(y_l) − log π_ref(y_l))]
    L_hard = −log σ(Δθ − γ · m_c)                              (Eq.5)
    L_soft = −log σ(Δθ) · (S̄(y_w) − S̄(y_l))_+                  (Eq.6)
    L_CM   = L_hard + α · 1[V_hard(y_w)=1] · L_soft            (Eq.7)
"""
from __future__ import annotations

import torch
import torch.nn.functional as F

# Table 1 超参数（论文默认值）
PAPER = {"beta": 0.1, "lam": 0.01, "gamma": 1.5, "alpha": 0.3,
         "lr_sft": 2e-5, "lr_dpo": 5e-7, "batch": 32, "epochs_sft": 3, "epochs_dpo": 1}


def _token_logps(logits: torch.Tensor, labels: torch.Tensor, chunk: int = 256) -> torch.Tensor:
    """逐 token 的 log p(y_t)，按序列分块计算以控制大词表下的峰值显存。labels 已右移对齐。"""
    outs = []
    for i in range(0, labels.size(1), chunk):
        lg = logits[:, i:i + chunk].float()
        lb = labels[:, i:i + chunk].masked_fill(labels[:, i:i + chunk] == -100, 0)
        outs.append(torch.log_softmax(lg, dim=-1).gather(-1, lb.unsqueeze(-1)).squeeze(-1))
    return torch.cat(outs, dim=1)


def _shift(logits: torch.Tensor, labels: torch.Tensor, response_mask: torch.Tensor):
    labels = labels[:, 1:].contiguous()
    logits = logits[:, :-1]
    mask = (response_mask[:, 1:] > 0) & (labels != -100)
    # Cross entropy on prompt positions retained a full FP32 vocabulary tensor
    # for each context. Select only supervised positions, keeping exact sums.
    if logits.shape[:2] != labels.shape:
        raise ValueError("logits and labels are misaligned")
    return logits, labels, mask


def sequence_logps(logits: torch.Tensor, labels: torch.Tensor, response_mask: torch.Tensor) -> torch.Tensor:
    """每个序列在 response token 上的 Σ log p(y_t)。labels 中非 response 位置已被置为 −100。"""
    logits, labels, mask = _shift(logits, labels, response_mask)
    return torch.stack([_token_logps(lg[m].unsqueeze(0), lb[m].unsqueeze(0)).sum()
                        if m.any() else lg[0, 0].float() * 0
                        for lg, lb, m in zip(logits, labels, mask)])


def dpo_delta(policy_c: torch.Tensor, policy_r: torch.Tensor, ref_c: torch.Tensor, ref_r: torch.Tensor,
              beta: float) -> torch.Tensor:
    """Δθ = β_d[(π_c − ref_c) − (π_r − ref_r)]，各项为序列 log-prob。"""
    return beta * ((policy_c - ref_c) - (policy_r - ref_r))


def cm_dpo_loss(policy_c, policy_r, ref_c, ref_r, delta_v, soft_c, soft_l, hard_ok=None, *,
                beta: float = PAPER["beta"], lam: float = PAPER["lam"], gamma: float = PAPER["gamma"],
                alpha: float = PAPER["alpha"], use_margin: bool = True, use_soft: bool = True) -> dict:
    """逐样本计算后取均值。use_margin=False 且 use_soft=False 即标准 DPO（β_d 相同）。"""
    dt = dpo_delta(policy_c, policy_r, ref_c, ref_r, beta)
    margin = gamma * torch.tanh(lam * delta_v) if use_margin else torch.zeros_like(dt)
    l_hard = -F.logsigmoid(dt - margin)
    soft_gain = (soft_c - soft_l).clamp_min(0.0)
    gate = torch.ones_like(dt) if hard_ok is None else hard_ok.to(dt.dtype)
    l_soft = -F.logsigmoid(dt) * soft_gain * gate
    loss = l_hard + (alpha * l_soft if use_soft else torch.zeros_like(l_hard))
    return {"loss": loss.mean(), "l_hard": l_hard.mean(), "l_soft": l_soft.mean(),
            "accuracies": ((policy_c - policy_r) > 0).float().mean()}


def sft_loss(logits: torch.Tensor, labels: torch.Tensor, response_mask: torch.Tensor) -> torch.Tensor:
    """仅对 response token 计算的因果语言模型损失（交叉熵 = −log p(y_t)，分块计算）。"""
    count = ((response_mask[:, 1:] > 0) & (labels[:, 1:] != -100)).sum()
    return -sequence_logps(logits, labels, response_mask).sum() / count.clamp_min(1)
