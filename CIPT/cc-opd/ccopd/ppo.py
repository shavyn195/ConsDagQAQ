"""单卡 CC-OPD 训练循环（替代 verl + Ray 多卡编排；机制与论文 Alg.1 一致）。

每个 verl-step：
  1. student 对 rollout_batch 条指令各采样 rollouts_per_prompt 条响应（T=1.0 / top-p=1.0）；
  2. 旧策略 log-prob 与 teacher 在 full-context 下的 log-prob；
  3. 对每条响应、每条约束做留一法打分，δ(t)=Σ_i[ℓ(C;t)−ℓ(C\\{c_i};t)]；
  4. r_t = −KL_hat_t + λ·clip(δ_t, ±c)，A_t = r_t（无 critic）；
  5. 一次 PPO 更新（ε=0.2），只更新 student 的 LoRA。
"""
from __future__ import annotations

import hashlib
import math
import random
import time
from pathlib import Path

import torch

from common.logging_utils import RunLogger
from common.runtime import autocast
from common.modeling import enable_gradient_checkpointing, load_causal_lm, load_peft, no_cache, trainable_parameters
from common.training import epoch_window, finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .hir import build_cf_instruction, train_rows
from .reward import PAPER, cc_opd_reward, ppo_policy_loss, topk_reverse_kl


def encode_prompt(tok, text: str, *, workflow=False) -> list[int]:
    if workflow:
        from ciptlib.train import PLANNER_SYSTEM
        from cmdpo.data import prompt_ids
        return prompt_ids(tok, PLANNER_SYSTEM, text)
    from cmdpo.data import CHAT_KWARGS  # 与训练/评测统一的 chat template 参数
    return tok.apply_chat_template([{"role": "user", "content": text}], tokenize=True, add_generation_prompt=True, **CHAT_KWARGS)


def eligible_rows(cfg, tok, rows: list[dict]) -> tuple[list[dict], dict]:
    """Filter once before epoch traversal; coverage refers to eligible prompts."""
    limit = int(cfg.get("train.cc_opd.max_prompt_len", default=10**9))
    kept = [r for r in rows if len(encode_prompt(tok, r["prompt"])) <= limit]
    stats = {"prompts_total": len(rows), "prompts_eligible": len(kept), "prompts_too_long": len(rows) - len(kept)}
    if not kept:
        raise ValueError(f"No eligible training prompts under max_prompt_len={limit}")
    return kept, stats




def _pad_batch(seqs: list[list[int]], pad_id: int, device) -> torch.Tensor:
    n = max(len(s) for s in seqs)
    return torch.tensor([s + [pad_id] * (n - len(s)) for s in seqs], device=device)


def _token_logps(model, input_ids: torch.Tensor, seq_lens: list[int], resp_lens: list[int], chunk: int = 256) -> list[torch.Tensor]:
    """每个样本响应 token 的逐 token log-prob；序列右侧有 padding，按各自 seq_len 定位响应区间，分块控制显存。
    响应第 t 个 token（位置 S-L+t）由位置 S-L+t-1 的 logits 预测。"""
    spans = _response_logits(model, input_ids, seq_lens, resp_lens)
    out = []
    for j, logits in enumerate(spans):
        end, length = seq_lens[j], resp_lens[j]
        targets = input_ids[j, end-length:end]
        parts = []
        for a in range(0, length, chunk):
            lp = torch.log_softmax(logits[a:a+chunk].float(), dim=-1)
            parts.append(lp.gather(-1, targets[a:a+chunk, None]).squeeze(-1))
        out.append(torch.cat(parts))
    return out


def _response_logits(model, ids, seq_lens, resp_lens):
    """Skip the common prompt prefix in the Qwen LM head, preserving right-pad offsets."""
    import inspect
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    start = min(s - n - 1 for s, n in zip(seq_lens, resp_lens))
    if start < 0 or min(resp_lens) <= 0:
        raise ValueError("Missing prompt or response")
    kw = {}
    if "logits_to_keep" in inspect.signature(base.forward).parameters:
        kw["logits_to_keep"] = ids.size(1) - start
    logits = model(input_ids=ids, **kw).logits
    offset = ids.size(1) - logits.size(1)
    if offset < 0 or offset > start:
        raise ValueError("LM head did not return all response predictions")
    return [logits[i, end-n-1-offset:end-1-offset] for i, (end, n) in enumerate(zip(seq_lens, resp_lens))]


def _direct_update(cfg, student, teacher, group, micro, pad, alpha):
    """One optimizer minibatch. Teacher frozen, no rollout KL, reward, or PPO."""
    device = cfg.resolve_device()
    denom = sum(len(s["response_ids"]) for s in group)
    total = 0.0
    for i in range(0, len(group), micro):
        chunk = group[i:i+micro]
        ids = _pad_batch([s["prompt_ids"] + s["response_ids"] for s in chunk], pad, device)
        lens = _lens(chunk)
        with torch.no_grad(), autocast(cfg, device), no_cache(teacher):
            support = [x.topk(32, dim=-1) for x in _response_logits(teacher, ids, *lens)]
        with autocast(cfg, device), no_cache(student):
            pred = _response_logits(student, ids, *lens)
            loss = sum(topk_reverse_kl(x.gather(-1, t.indices), t.values, alpha).sum()
                       for x, t in zip(pred, support)) / denom
        loss.backward()
        total += loss.detach().item()
        del pred, loss
    return total


def _lens(samples: list[dict], prompts: list[list[int]] | None = None) -> tuple[list[int], list[int]]:
    prompts = prompts or [s["prompt_ids"] for s in samples]
    resp = [len(s["response_ids"]) for s in samples]
    return [len(p) + r for p, r in zip(prompts, resp)], resp


def _cut_at_eos(ids: list[int], eos_id: int) -> list[int]:
    """截到首个 EOS（含 EOS 本身）。batch generate 里提前停止的样本其后是 padding，
    padding 不得进训练：mask 是按 response_ids 全一构造的，所以截断必须在 rollout 处完成。"""
    return ids[:ids.index(eos_id) + 1] if eos_id in ids else ids


@torch.no_grad()
def rollout(cfg, student, tok, rows: list[dict], n: int, *, temperature: float = 1.0, top_p: float = 1.0,
            top_k: int | None = None, max_new_tokens: int | None = None) -> list[dict]:
    """每条指令采样 n 条响应，返回 [{row, prompt_ids, response_ids}]。
    CC-OPD student 默认 T=1.0 / top-p=1.0 / top-k 关闭、response 1024（Table 4）；
    GRPO teacher 按 Table 5 传 T=0.99 / top-p=0.99 / top-k=100 / response 2048。"""
    student.eval()
    tok.padding_side = "left"
    max_new = int(max_new_tokens or cfg.get("train.cc_opd.max_response_len"))
    workflow = bool(rows and "cf_prompts" in rows[0])
    max_prompt = int(cfg.get("train.cipt.max_len" if workflow else "train.cc_opd.max_prompt_len", default=10**9))
    out, bs = [], int(cfg.get("train.cc_opd.rollout_chunk", default=cfg.get("inference.decode.eval_batch", default=4)))
    device = cfg.resolve_device()
    for i in range(0, len(rows), bs):
        chunk = rows[i:i + bs]
        # Table 4 的 max prompt length：超长行整体跳过（full/LOO 上下文同源截断会破坏语义，宁缺毋滥）
        chunk = [r for r in chunk if len(encode_prompt(tok, r["prompt"], workflow=workflow)) <= max_prompt]
        if not chunk:
            continue
        prompts = [encode_prompt(tok, r["prompt"], workflow=workflow) for r in chunk]
        enc = tok.pad({"input_ids": prompts}, padding=True, return_tensors="pt")
        enc = {k: v.to(device) for k, v in enc.items()}
        gen = student.generate(**enc, use_cache=True, repetition_penalty=1.0, max_new_tokens=max_new, do_sample=True, temperature=temperature, top_p=top_p,
                               top_k=(top_k if top_k is not None else 0),
                               num_return_sequences=n, pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
        plen = enc["input_ids"].shape[1]
        for j, r in enumerate(chunk):
            for k in range(n):
                ids = _cut_at_eos(gen[j * n + k, plen:].tolist(), tok.eos_token_id)
                out.append({"row": r, "prompt_ids": prompts[j], "response_ids": ids})
    return out


@torch.no_grad()
def teacher_signal(cfg, teacher, tok, samples: list[dict], *, rho: float = PAPER["rho"], shaping: bool = True) -> dict:
    """teacher 在 full-context 与留一上下文上的逐 token log-prob → δ(t)。
    同一 roll-out 在全部 |C|+1 个 teacher 上下文间共享（§3.1：只有 prompt 变化）。"""
    if not 0 < rho <= 1:
        raise ValueError("rho must be in (0, 1]")
    if not samples:
        raise ValueError("No usable rollout samples; check prompt length and generation budget")
    teacher.eval()
    micro = int(cfg.get("train.cc_opd.micro_batch", default=2))
    device = cfg.resolve_device()
    pad = tok.pad_token_id
    full: list = [None] * len(samples)
    for i in range(0, len(samples), micro):
        chunk = samples[i:i + micro]
        ids = _pad_batch([s["prompt_ids"] + s["response_ids"] for s in chunk], pad, device)
        with autocast(cfg, device), no_cache(teacher):
            lps = _token_logps(teacher, ids, *_lens(chunk))
        for j, lp in enumerate(lps):
            full[i + j] = lp.cpu()
    teacher.eval()
    delta: list = [torch.zeros_like(f) for f in full]
    if not shaping:
        return {"full_lp": full, "delta": delta}
    # 留一上下文按"约束位置"分批：同一位置的多个样本拼成一个 batch 前向，避免逐条前向
    max_c = max(len(s["row"]["criteria"]) for s in samples)
    def context(row, ci):
        if "cf_prompts" in row:
            return encode_prompt(tok, row["cf_prompts"][ci], workflow=True)
        return encode_prompt(tok, build_cf_instruction(row["prompt"], row["criteria"], ci))

    for ci in range(max_c):
        contexts = {}
        for i in range(0, len(samples), micro):
            chunk = [(k, s) for k, s in enumerate(samples[i:i+micro], i)
                     if ci < len(s["row"]["criteria"]) and _keep_constraint(s, ci, rho)]
            if not chunk:
                continue
            p_cfs = []
            for _, sample in chunk:
                row = sample["row"]
                if id(row) not in contexts:
                    contexts[id(row)] = context(row, ci)
                p_cfs.append(contexts[id(row)])
            ids_cf = _pad_batch([p + s["response_ids"] for p, (_, s) in zip(p_cfs, chunk)], pad, device)
            with autocast(cfg, device), no_cache(teacher):
                lps_cf = _token_logps(teacher, ids_cf, *_lens([s for _, s in chunk], p_cfs))
            for (k, s), lp_cf in zip(chunk, lps_cf):
                # App.F：保留 ceil(ρ|C|) 条约束，并按 |C|/ceil(ρ|C|) 缩放
                n_c = len(s["row"]["criteria"])
                k_keep = max(1, math.ceil(rho * n_c))
                delta[k] += (n_c / k_keep) * (full[k] - lp_cf.cpu())
    return {"full_lp": full, "delta": delta}


def _keep_constraint(s: dict, ci: int, rho: float) -> bool:
    """App.F：按比例 ρ 子采样 ceil(ρ|C|) 条约束（每条样本确定性抽样），ρ=1 时全部保留。"""
    if rho >= 1.0:
        return True
    n = len(s["row"]["criteria"])
    k = max(1, math.ceil(rho * n))
    # 用 sha256 替代内置 hash()：后者受 PYTHONHASHSEED 影响，跨进程不可复现
    digest = hashlib.sha256(s["row"]["prompt"].encode("utf-8")).digest()
    seed = (len(s["response_ids"]) * 7919 + int.from_bytes(digest[:8], "big") % 100003) ^ n
    return ci in random.Random(seed).sample(range(n), k)


def _student_logps(cfg, student, samples, micro: int, pad_id: int, grad: bool) -> list[torch.Tensor]:
    device = cfg.resolve_device()
    out = []
    ctx = torch.enable_grad() if grad else torch.no_grad()
    with ctx:
        for i in range(0, len(samples), micro):
            chunk = samples[i:i + micro]
            ids = _pad_batch([s["prompt_ids"] + s["response_ids"] for s in chunk], pad_id, device)
            with autocast(cfg, device), no_cache(student):
                out.extend(_token_logps(student, ids, *_lens(chunk)))
    return out


def run_cc_opd(cfg, *, data_path: str, teacher_adapter: str | None, run_dir: str, steps: int | None = None,
               shaping: bool = True, lam: float = PAPER["lam"], c: float = PAPER["c"], rho: float = PAPER["rho"],
               lr: float | None = None, label: str = "cc_opd", log: RunLogger | None = None,
               seed: int = 0, rollout_batch: int | None = None, direct=None) -> dict:
    """shaping=False 即 vanilla OPD（消融对照）。"""
    if direct and (direct not in ("rkl", "srkl") or shaping or not teacher_adapter):
        raise ValueError("Teacher-TopK requires an independent teacher and no shaping")
    tcfg = cfg.get("train.cc_opd")
    device = cfg.resolve_device()
    student, tok = load_causal_lm(cfg, "cc_opd.student", lora_train_key="cc_opd")
    teacher, _ = (load_peft(cfg, "cc_opd.teacher", teacher_adapter, trainable=False) if teacher_adapter
                  else load_causal_lm(cfg, "cc_opd.teacher"))
    student.to(device).train()
    enable_gradient_checkpointing(student)
    teacher.to(device).eval()
    rows, coverage = eligible_rows(cfg, tok, train_rows(data_path))  # held-out IDs already excluded
    total = steps or int(cfg.get("demo.steps", default=0)) or PAPER["verl_steps"]
    lr = (lr or PAPER["lr"]) * cfg.lr_scale("cc_opd")
    opt = make_optimizer(trainable_parameters(student), lr, weight_decay=PAPER["weight_decay"])
    sch = warmup_constant(opt, 0, total)  # Table 4：constant LR，无 warmup
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, student, opt, sch)
    rb = int(rollout_batch or tcfg["rollout_batch"])
    log = log or RunLogger(label, cfg.path("log_dir"), {"steps": total, "lr": lr, "shaping": shaping, "lam": lam, "c": c,
                                                        "rho": rho, "device": cfg.name, "seed": seed,
                                                        "sampling": "shuffled_epochs_v3", **coverage,
                                                        "rollout_batch": rb,
                                                        "rollouts_per_prompt": int(tcfg["rollouts_per_prompt"])})
    micro, pad = int(tcfg["micro_batch"]), tok.pad_token_id
    step, t0 = start, time.time()
    while step < total:
        batch_rows = [rows[i] for i in epoch_window(len(rows), step, rb, seed)]
        samples = [s for s in rollout(cfg, student, tok, batch_rows, int(tcfg["rollouts_per_prompt"])) if s["response_ids"]]
        if len(samples) != rb * int(tcfg["rollouts_per_prompt"]):
            raise RuntimeError("Incomplete student rollout")
        if direct:
            student.train()
            losses, grads = [], []
            mb_size = int(tcfg.get("mini_batch") or len(samples))
            for m0 in range(0, len(samples), mb_size):
                opt.zero_grad(set_to_none=True)
                losses.append(_direct_update(cfg, student, teacher, samples[m0:m0+mb_size],
                                             micro, pad, 0.1 if direct == "srkl" else 0.0))
                grads.append(finish_step(opt, sch))
            step += 1
            log.log(step, trajectories=len(samples), updates=len(grads), loss=sum(losses)/len(losses),
                    grad_norm=sum(grads)/len(grads), time=round(time.time() - t0, 1))
            if step % min(5, max(1, total // 10)) == 0 or step == total:
                save_checkpoint(run_dir, student, opt, sch, step)
            continue
        old = _student_logps(cfg, student, samples, micro, pad, grad=False)
        sig = teacher_signal(cfg, teacher, tok, samples, rho=rho, shaping=shaping)
        advs = []
        for i, s in enumerate(samples):
            mask = torch.ones(len(s["response_ids"]))
            r = cc_opd_reward(old[i].cpu(), sig["full_lp"][i], sig["delta"][i], mask, lam=lam, c=c, enabled=shaping)
            advs.append(r["advantages"])
        student.train()
        stats, n_updates = {"loss": 0.0, "ratio_mean": 0.0, "clipfrac": 0.0}, 0
        # Table 4：PPO epochs 1 / mini-batch 128 —— 每个 mini-batch 单独做一次 optimizer step
        # （verl 语义：第一批更新后，后续批的 ratio 相对 old rollout 重新计算），微批 micro 只管显存分片
        mb_size = int(tcfg.get("mini_batch") or len(samples))
        grads = []
        for m0 in range(0, len(samples), mb_size):
            opt.zero_grad(set_to_none=True)
            group = samples[m0:m0 + mb_size]
            g_tokens = sum(len(s["response_ids"]) for s in group)
            for i0 in range(0, len(group), micro):
                chunk = group[i0:i0 + micro]
                new = _student_logps(cfg, student, chunk, micro, pad, grad=True)
                batch_loss = 0.0
                for j, s in enumerate(chunk):
                    i = m0 + i0 + j
                    o = ppo_policy_loss(new[j], old[i].to(device), advs[i].to(device),
                                        torch.ones(len(s["response_ids"]), device=device))
                    # 分母是本 mini-batch 的响应 token 数（verl masked_mean 语义）；
                    # 此前用全 rollout 批的 len(samples)，A800 下每个 mini-batch 的有效梯度被稀释 8 倍
                    batch_loss = batch_loss + o["loss"] * len(s["response_ids"]) / g_tokens
                    for k in stats:
                        stats[k] += float(o[k])
                    n_updates += 1
                batch_loss.backward()  # 同一 micro-batch 共享一次前向，只做一次 backward
            grads.append(finish_step(opt, sch))
        gn = sum(grads) / max(1, len(grads))
        step += 1
        log.log(step, trajectories=len(samples), updates=len(grads), **{k: v / max(1, n_updates) for k, v in stats.items()}, grad_norm=gn,
                reward_mean=sum(float(a.mean()) for a in advs) / max(1, len(advs)), time=round(time.time() - t0, 1))
        if step % min(5, max(1, total // 10)) == 0 or step == total:
            save_checkpoint(run_dir, student, opt, sch, step)
            if tcfg.get("teacher_mini_batch") and step in (total // 4, total // 2, 3 * total // 4):
                import shutil
                shutil.copytree(run_dir / "adapter", run_dir / f"milestone_{step}" / "adapter", dirs_exist_ok=True)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}
