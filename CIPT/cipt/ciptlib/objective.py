"""CIPT 目标函数（CIPT_Research_Proposal §2.3，Eq.5–7）。纯 torch。

    r_θ(z,a)   = log π_θ(a|z) − log π_ref(a|z)
    m_θ(z;a,b) = log π_θ(a|z) − log π_θ(b|z)                       （margin，不经 reference）
    L_pair = −log σ(β[r(z_0,a) − r(z_0,b)]) − log σ(β[r(z_1,b) − r(z_1,a)])     Eq.5
    L_flip = [µ − m(z_0;a,b)]_+ + [µ + m(z_1;a,b)]_+                           Eq.6
    L_inv  = JS( P(z_0), P(z'_0) )，P(z) = σ(m(z;a,b))，z' 为同一约束的隐式表达   （§2.3）
    L      = E_flip[L_pair + λ_f·L_flip] + λ_i·E_{E/I}·L_inv + λ_s·L_SFT          Eq.7
"""
from __future__ import annotations

import math

import torch
import torch.nn.functional as F

# 论文未给出 β、µ、λ 的取值（proposal §2.3），以下为自行决策的默认值，见 docs/deviation_log.md
DEFAULTS = {"beta": 1.0, "mu": 1.0, "lam_flip": 1.0, "lam_inv": 1.0, "lam_sft": 0.0}


def margin(logp_a: torch.Tensor, logp_b: torch.Tensor) -> torch.Tensor:
    return logp_a - logp_b


def cipt_loss(pa0, pb0, pa1, pb1, ref_a0, ref_b0, ref_a1, ref_b1, *,
              pa0_impl=None, pb0_impl=None, pa1_impl=None, pb1_impl=None,
              beta: float = DEFAULTS["beta"], mu: float = DEFAULTS["mu"],
              lam_flip: float = DEFAULTS["lam_flip"], lam_inv: float = DEFAULTS["lam_inv"],
              use_pair: bool = True, use_flip: bool = True, use_inv: bool = True,
              lam_sft: float = 0.0) -> dict:
    """所有参数均为逐样本的序列 log-prob 张量 [B]。
    use_pair=False 时 L_pair 项去掉；use_flip / use_inv 同理（三项可独立消融）。"""
    r_a0, r_b0 = pa0 - ref_a0, pb0 - ref_b0
    r_a1, r_b1 = pa1 - ref_a1, pb1 - ref_b1
    l_pair = -F.logsigmoid(beta * (r_a0 - r_b0)) - F.logsigmoid(beta * (r_b1 - r_a1))
    m0, m1 = margin(pa0, pb0), margin(pa1, pb1)
    l_flip = F.relu(mu - m0) + F.relu(mu + m1)
    zero = torch.zeros_like(l_pair)
    # 二元分布的 Jensen–Shannon 散度（以 2 为底）：显式 vs 隐式请求在 z_0、z_1 上各算一次并取平均（§2.3 E_{E/I}）
    def js(p_exp, p_imp):
        p_exp, p_imp = p_exp.clamp(1e-7, 1 - 1e-7), p_imp.clamp(1e-7, 1 - 1e-7)
        def kl(p, q):
            return p * torch.log(p / q) + (1 - p) * torch.log((1 - p) / (1 - q))
        mix = (p_exp + p_imp) / 2
        return (kl(p_exp, mix) + kl(p_imp, mix)) / 2 / math.log(2.0)
    if use_inv and pa0_impl is not None and pb0_impl is not None:
        invs = [js(torch.sigmoid(m0), torch.sigmoid(margin(pa0_impl, pb0_impl)))]
        if pa1_impl is not None and pb1_impl is not None:
            invs.append(js(torch.sigmoid(m1), torch.sigmoid(margin(pa1_impl, pb1_impl))))
        l_inv = sum(invs) / len(invs)
    else:
        l_inv = zero
    if lam_sft < 0 or lam_flip < 0 or mu <= 0 or beta <= 0:
        raise ValueError("Invalid CIPT weights or margins")
    # Eq.7: mean sequence NLL of the two certified winners (including EOS).
    retention = -(pa0 + pb1) / 2
    total = ((l_pair if use_pair else zero) + (lam_flip * l_flip if use_flip else zero)
             + (lam_inv * l_inv if use_inv else zero) + lam_sft * retention)
    return {"loss": total.mean(), "l_sft": retention.mean(), "l_pair": l_pair.mean(), "l_flip": l_flip.mean(), "l_inv": l_inv.mean(),
            "flip_rate": ((m0 > 0) & (m1 < 0)).float().mean()}
