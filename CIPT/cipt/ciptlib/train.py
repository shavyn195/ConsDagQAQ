"""CIPT planner 训练（LoRA）。两阶段：先 SFT 预热 planner，再以 SFT checkpoint 为 frozen reference 做 CIPT。

compiler 冻结后才训练 planner；planner 的输入约束可用 gold 或 compiler 预测（后者只保留干预被正确表示的样本）。
"""
from __future__ import annotations

import json
import time
from collections import defaultdict
from pathlib import Path

import torch

from cmdpo.data import collate, prompt_ids
from cmdpo.objective import PAPER as CM_PAPER, sequence_logps, sft_loss
from common.logging_utils import RunLogger
from common.runtime import autocast
from common.modeling import enable_gradient_checkpointing, load_causal_lm, load_peft, no_cache, trainable_parameters
from common.training import epoch_window, finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .objective import cipt_loss
from .pairs import planner_context




PLANNER_SYSTEM = "You are the workflow planner."
COMPILER_SYSTEM = "You are the constraint compiler."


def encode(tok, prompt: str, target: str, max_len: int, system: str = PLANNER_SYSTEM) -> dict | None:
    p = prompt_ids(tok, system, prompt)
    r = tok(target, add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
    if len(p) + len(r) > max_len:
        return None
    return {"input_ids": p + r, "labels": [-100] * len(p) + r, "response_mask": [0] * len(p) + [1] * len(r)}


def _logps(cfg, model, tok, device, specs: list[tuple[str, str]], max_len: int, micro: int = 2) -> list[torch.Tensor]:
    """specs: [(prompt, target)] → 逐样本 response log-prob；任何样本因超长被丢弃都视为配置错误。"""
    out = []
    for i in range(0, len(specs), micro):
        exs = [e for e in (encode(tok, p, t, max_len) for p, t in specs[i:i + micro]) if e is not None]
        if len(exs) != len(specs[i:i + micro]):
            raise RuntimeError(f"{len(specs[i:i + micro]) - len(exs)} 条样本超过 max_len={max_len}，请调大设备配置的 max_len")
        b = collate(exs, tok.pad_token_id)
        b = {k: v.to(device) for k, v in b.items()}
        with autocast(cfg, device), no_cache(model):
            logits = model(input_ids=b["input_ids"], attention_mask=b["attention_mask"]).logits
            out.extend(x.squeeze(0) for x in sequence_logps(logits, b["labels"], b["response_mask"]).split(1))
    return out


def _sft_batch_loss(cfg, model, tok, device, examples, max_len, accum):
    exs = [e for e in (encode(tok, p, t, max_len) for p, t in examples) if e is not None]
    if not exs:
        return None
    b = collate(exs, tok.pad_token_id)
    b = {k: v.to(device) for k, v in b.items()}
    with autocast(cfg, device), no_cache(model):
        logits = model(input_ids=b["input_ids"], attention_mask=b["attention_mask"]).logits
        return sft_loss(logits, b["labels"], b["response_mask"]) / accum


def run_planner_sft(cfg, *, records, run_dir: str, steps: int | None = None, log: RunLogger | None = None,
                    seed: int = 0) -> dict:
    """Stage 1：在 (z_0 → a) 上做 LoRA SFT，让 planner 学会输出合法的工作流 JSON。"""
    model, tok = load_causal_lm(cfg, "cipt.planner", lora_train_key="cipt")
    device = cfg.resolve_device()
    model.to(device).train()
    enable_gradient_checkpointing(model)
    tcfg = cfg.get("train.cipt")
    # 均衡覆盖 z0/z1 与显式/隐式：每例的偏好方向 a（z0）与 b（z1）都出现，避免 SFT 产生单一 "a" 偏置
    examples = []
    for r in records:
        a, b = json.dumps(r["a"]), json.dumps(r["b"])
        examples += [(planner_context(r, "0", r["request_0_explicit"]), a),
                     (planner_context(r, "1", r["request_1_explicit"]), b),
                     (planner_context(r, "0", r["request_0_implicit"]), a),
                     (planner_context(r, "1", r["request_1_implicit"]), b)]
    per, accum = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"])
    total = steps or int(cfg.get("demo.steps", default=0)) or CM_PAPER["epochs_sft"] * (len(examples) // (per * accum) + 1)
    opt = make_optimizer(trainable_parameters(model), CM_PAPER["lr_sft"] * cfg.lr_scale("cipt"))
    sch = warmup_constant(opt, int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, model, opt, sch)
    log = log or RunLogger("cipt_sft", cfg.path("log_dir"), {"steps": total, "device": cfg.name, "seed": seed})
    step, t0 = start, time.time()
    while step < total:
        window = epoch_window(len(examples), step, per * accum, seed)
        losses = []
        for mb in range(accum):
            loss = _sft_batch_loss(cfg, model, tok, device, [examples[i] for i in window[mb * per:(mb + 1) * per]], tcfg["max_len"], accum)
            if loss is None:
                continue
            loss.backward()
            losses.append(loss.item() * accum)
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=sum(losses) / max(1, len(losses)), grad_norm=gn, time=round(time.time() - t0, 1))
        if step % max(1, total // 10) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}


def pair_specs(r: dict, constraints: str) -> list[tuple[str, str]]:
    """一条配对样本展开成 8 个 (prompt, target)：z_0/z_1 的显式 a,b 与隐式 a,b。
    隐式请求在 constraints=predicted 时使用 c_*_implicit 预测（缺失回退 gold）。"""
    pred = r.get("pred", {}) if constraints == "predicted" else {}
    c0, c1 = pred.get("c_0_explicit") or r["c_0"], pred.get("c_1_explicit") or r["c_1"]
    # predicted 模式下隐式预测缺失时回退到显式预测（xE/xI 共享 canonical 谓词，同为 compiler 输出），
    # 不再回退 gold——gold 泄漏由 retained_pairs 前置过滤兜底（显式/隐式预测都必须表示干预约束）
    i0 = pred.get("c_0_implicit") or pred.get("c_0_explicit") or r["c_0"]
    i1 = pred.get("c_1_implicit") or pred.get("c_1_explicit") or r["c_1"]
    a, b = json.dumps(r["a"]), json.dumps(r["b"])
    return [(planner_context(r, "0", r["request_0_explicit"], c0), a), (planner_context(r, "0", r["request_0_explicit"], c0), b),
            (planner_context(r, "1", r["request_1_explicit"], c1), a), (planner_context(r, "1", r["request_1_explicit"], c1), b),
            (planner_context(r, "0", r["request_0_implicit"], i0), a), (planner_context(r, "0", r["request_0_implicit"], i0), b),
            (planner_context(r, "1", r["request_1_implicit"], i1), a), (planner_context(r, "1", r["request_1_implicit"], i1), b)]


def batch_specs(batch: list[dict], constraints: str) -> tuple[list, list]:
    """一个 mini-batch 的 (all_specs, ref_specs)。all_specs：每样本 8 项展平；
    ref_specs：每样本的前 4 项（显式 z_0/z_1 的 a、b）按样本对齐展平——
    reference 只参与 Eq.5/Eq.6 的四项，隐式请求的四项（第 5–8 项）不需要 reference。
    注意不能对展平后的 all_specs 截前缀 4×len(batch)：batch>1 时前缀会跨样本混入隐式项。"""
    per_sample = [pair_specs(r, constraints) for r in batch]
    return [s for ss in per_sample for s in ss], [s for ss in per_sample for s in ss[:4]]


def run_cipt(cfg, *, records, sft_dir: str, run_dir: str, steps: int | None = None, use_pair: bool = True, use_flip: bool = True,
             use_inv: bool = True, constraints: str = "gold", label: str = "cipt", log: RunLogger | None = None,
             beta: float | None = None, mu: float | None = None, lam_flip: float | None = None,
             lam_inv: float | None = None, seed: int = 0) -> dict:
    """Stage 2：CIPT（Eq.5–7）。use_pair / use_flip / use_inv 三项可独立关闭（消融开关）；
    beta / mu / lam_flip / lam_inv 缺省取 objective.DEFAULTS（λ 敏感性实验通过 CLI 传入）。"""
    from .objective import DEFAULTS
    kw = {k: v for k, v in {"beta": beta, "mu": mu, "lam_flip": lam_flip, "lam_inv": lam_inv}.items() if v is not None}
    tcfg = cfg.get("train.cipt")
    device = cfg.resolve_device()
    policy, tok = load_peft(cfg, "cipt.planner", sft_dir, trainable=True)
    reference, _ = load_peft(cfg, "cipt.planner", sft_dir, trainable=False)
    policy.to(device).train()
    enable_gradient_checkpointing(policy)
    reference.to(device).eval()
    per, accum, max_len = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"]), int(tcfg["max_len"])
    total = steps or int(cfg.get("demo.steps", default=0)) or CM_PAPER["epochs_dpo"] * (len(records) // (per * accum) + 1)
    opt = make_optimizer(trainable_parameters(policy), CM_PAPER["lr_dpo"] * cfg.lr_scale("cipt"))
    sch = warmup_constant(opt, int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, policy, opt, sch)
    log = log or RunLogger("cipt_" + label, cfg.path("log_dir"), {"steps": total, "device": cfg.name, "seed": seed,
                                                                   "use_pair": use_pair, "use_flip": use_flip,
                                                                   "use_inv": use_inv, "constraints": constraints,
                                                                   "beta": kw.get("beta", DEFAULTS["beta"]), "mu": kw.get("mu", DEFAULTS["mu"]),
                                                                   "lam_flip": kw.get("lam_flip", DEFAULTS["lam_flip"]),
                                                                   "lam_inv": kw.get("lam_inv", DEFAULTS["lam_inv"])})
    step, t0 = start, time.time()
    while step < total:
        window = epoch_window(len(records), step, per * accum, seed)
        agg, n_samples, n_mb = defaultdict(float), 0, 0
        for mb in range(accum):
            batch = [records[i] for i in window[mb * per:(mb + 1) * per]]
            if not batch:
                continue
            specs, ref_specs = batch_specs(batch, constraints)
            with torch.no_grad():
                ref_lp = _logps(cfg, reference, tok, device, ref_specs, max_len)
            pol_lp = _logps(cfg, policy, tok, device, specs, max_len)
            for bi in range(len(batch)):
                k = 8 * bi
                pa0, pb0, pa1, pb1, pa0i, pb0i, pa1i, pb1i = pol_lp[k:k + 8]
                ra0, rb0, ra1, rb1 = ref_lp[4 * bi:4 * bi + 4]
                o = cipt_loss(pa0, pb0, pa1, pb1, ra0, rb0, ra1, rb1,
                              pa0_impl=pa0i, pb0_impl=pb0i, pa1_impl=pa1i, pb1_impl=pb1i,
                              use_pair=use_pair, use_flip=use_flip, use_inv=use_inv, **kw)
                (o["loss"] / (accum * len(batch))).backward()
                for kk in ("loss", "l_pair", "l_flip", "l_inv", "flip_rate"):
                    agg[kk] += float(o[kk])
                n_samples += 1
            n_mb += 1
        if n_mb == 0:
            raise RuntimeError("本步没有任何可用样本")
        if n_mb != accum:
            scale = accum / n_mb
            for p in trainable_parameters(policy):
                if p.grad is not None:
                    p.grad.mul_(scale)
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, **{kk: v / max(1, n_samples) for kk, v in agg.items()}, grad_norm=gn, time=round(time.time() - t0, 1))
        if step % max(1, total // 10) == 0 or step == total:
            save_checkpoint(run_dir, policy, opt, sch, step)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}


def evaluate_planner(cfg, model, tok, records, constraints: str = "gold", strict: bool = False) -> dict:
    """held-out 配对上的翻转准确率：C_0 下偏好 a、C_1 下偏好 b（按序列 log-prob 比较）。

    constraints="predicted" 且 compiler 未预测出约束时：strict=False 回退 gold 并计入 fallback
    （此时结果只反映"小型候选计划偏好翻转链路"，不能证明 compiler→planner 全链路）；strict=True
    跳过该样本并计入 n_fallback（分母只含被评测的样本）。"""
    device = cfg.resolve_device()
    model.eval()
    stats = {"acc_0": 0, "acc_1": 0, "both": 0, "n": 0, "n_fallback": 0, "n_total": len(records)}
    for r in records:
        a, b = json.dumps(r["a"]), json.dumps(r["b"])
        pred = r.get("pred", {}) if constraints == "predicted" else {}
        if constraints == "predicted" and strict and not (pred.get("c_0_explicit") and pred.get("c_1_explicit")):
            stats["n_fallback"] += 1
            continue
        if pred.get("c_0_explicit") and pred.get("c_1_explicit"):
            c0, c1 = pred["c_0_explicit"], pred["c_1_explicit"]
        elif constraints == "predicted":
            stats["n_fallback"] += 1
            c0, c1 = r["c_0"], r["c_1"]  # 非 strict：回退 gold
        else:
            c0, c1 = r["c_0"], r["c_1"]
        specs = [(planner_context(r, "0", r["request_0_explicit"], c0), a), (planner_context(r, "0", r["request_0_explicit"], c0), b),
                 (planner_context(r, "1", r["request_1_explicit"], c1), a), (planner_context(r, "1", r["request_1_explicit"], c1), b)]
        with torch.no_grad():
            lp = _logps(cfg, model, tok, device, specs, int(cfg.get("train.cipt.max_len")))
        ok0, ok1 = bool(lp[0] > lp[1]), bool(lp[3] > lp[2])
        stats["acc_0"] += int(ok0)
        stats["acc_1"] += int(ok1)
        stats["both"] += int(ok0 and ok1)
        stats["n"] += 1
    n = max(1, stats["n"])
    # 端到端主指标用全量分母（compiler 失败/回退计失败）；coverage 与条件成功率一并报告，
    # 避免 strict 模式跳过编译失败样本后 both=1.0 的虚高（审计第 4 条）
    return {"acc_0": stats["acc_0"] / n, "acc_1": stats["acc_1"] / n, "both": stats["both"] / n,
            "n": stats["n"], "n_fallback": stats["n_fallback"], "n_total": stats["n_total"],
            "compile_coverage": stats["n"] / max(1, stats["n_total"]),
            "both_all": stats["both"] / max(1, stats["n_total"])}
