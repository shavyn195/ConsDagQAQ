"""CM-DPO 两阶段训练（论文 §5.4）：Stage 1 SFT → Stage 2 CM-DPO。

Stage 2 的 policy 从 SFT checkpoint 初始化，frozen reference 即该 SFT checkpoint，
且训练目标只作用于去掉 reasoning trace 的最终计划（Alg.2 输入：SFT-init, frozen, D）。
"""
from __future__ import annotations

import math
import random
import time
from pathlib import Path

import torch

from common.logging_utils import RunLogger
from common.runtime import autocast
from common.modeling import enable_gradient_checkpointing, load_causal_lm, load_peft, no_cache, trainable_parameters
from common.training import finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from . import data as D
from .objective import PAPER, cm_dpo_loss, sequence_logps, sft_loss


def _total_steps(steps: int | None, epochs: int, n: int, eff_batch: int) -> int:
    return steps if steps else epochs * math.ceil(n / eff_batch)


def run_sft(cfg, *, data_path: str, run_dir: str, steps: int | None = None, epochs: int | None = None,
            lr: float | None = None, trace: bool = True, log: RunLogger | None = None, seed: int = 0) -> dict:
    """Stage 1：在带 reasoning trace 的 gold 计划上做 SFT（LoRA）。trace=False 时只训最终计划。"""
    tcfg = cfg.get("train.cmd_dpo_sft")
    model, tok = load_causal_lm(cfg, "cmd_dpo.backbone", lora_train_key="cmd_dpo_sft")
    device = cfg.resolve_device()
    model.to(device).train()
    enable_gradient_checkpointing(model)
    records = D.read_jsonl(data_path)
    per, accum = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"])
    epochs = epochs if epochs is not None else PAPER["epochs_sft"]
    total = _total_steps(steps, epochs, len(records), per * accum)
    lr = (lr or PAPER["lr_sft"]) * cfg.lr_scale("cmd_dpo_sft")
    opt = make_optimizer(trainable_parameters(model), lr)
    sch = warmup_constant(opt, int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, model, opt, sch)
    log = log or RunLogger("cmdpo_sft", cfg.path("log_dir"), {"steps": total, "lr": lr, "eff_batch": per * accum,
                                                               "device": cfg.name, "seed": seed})
    order = list(range(len(records)))
    step, t0 = start, time.time()
    while step < total:
        random.Random(step + seed * 1_000_003).shuffle(order)
        losses = []
        offset = (step - start) * per * accum % max(1, len(records))
        window = [order[(offset + i) % len(order)] for i in range(per * accum)]
        for mb in range(accum):
            examples = []
            for idx in window[mb * per:(mb + 1) * per]:
                r = records[idx]
                ex = D.encode_example(tok, r["system_prompt"], r["query"], r["target_with_trace" if trace else "target"], tcfg["max_len"])
                if ex is not None:
                    examples.append(ex)
            if not examples:
                continue
            batch = D.collate(examples, tok.pad_token_id)
            batch = {k: v.to(device) for k, v in batch.items()}
            with autocast(cfg, device), no_cache(model):
                logits = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"]).logits
                loss = sft_loss(logits, batch["labels"], batch["response_mask"]) / accum
            loss.backward()
            losses.append(loss.item() * accum)
        if not losses:
            raise RuntimeError(f"本步没有任何可用样本（检查 max_len={tcfg['max_len']} 是否小于 prompt+target 长度）")
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=sum(losses) / max(1, len(losses)), grad_norm=gn, lr=sch.get_last_lr()[0], time=round(time.time() - t0, 1))
        if step % max(1, total // 10) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
    log.close()
    return {"steps": step, "lr": lr, "run_dir": str(run_dir)}


def _logps(model, batch) -> torch.Tensor:
    logits = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"]).logits
    return sequence_logps(logits, batch["labels"], batch["response_mask"])


def run_dpo(cfg, *, data_path: str, sft_dir: str, run_dir: str, steps: int | None = None, epochs: int | None = None,
            lr: float | None = None, use_margin: bool = True, use_soft: bool = True, label: str = "cm_dpo",
            log: RunLogger | None = None, delta_field: str = "delta_v", seed: int = 0,
            severity_mode: str = "raw") -> dict:
    """Stage 2：CM-DPO（消融：use_margin=False / use_soft=False → 标准 DPO）。"""
    tcfg = cfg.get("train.cmd_dpo")
    device = cfg.resolve_device()
    policy, tok = load_peft(cfg, "cmd_dpo.backbone", sft_dir, trainable=True)
    reference, _ = load_peft(cfg, "cmd_dpo.backbone", sft_dir, trainable=False)
    policy.to(device).train()
    enable_gradient_checkpointing(policy)
    reference.to(device).eval()
    pairs = D.read_jsonl(data_path)
    per, accum = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"])
    epochs = epochs if epochs is not None else PAPER["epochs_dpo"]
    total = _total_steps(steps, epochs, len(pairs), per * accum)
    lr = (lr or PAPER["lr_dpo"]) * cfg.lr_scale("cmd_dpo")
    opt = make_optimizer(trainable_parameters(policy), lr)
    sch = warmup_constant(opt, int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, policy, opt, sch)
    log = log or RunLogger("cmdpo_" + label, cfg.path("log_dir"), {"steps": total, "lr": lr, "eff_batch": per * accum,
                                                                   "device": cfg.name, "use_margin": use_margin,
                                                                   "use_soft": use_soft, "seed": seed,
                                                                   "severity_mode": severity_mode})
    order = list(range(len(pairs)))
    step, t0, out = start, time.time(), {"loss": torch.tensor(0.0)}
    while step < total:
        random.Random(step + seed * 1_000_003).shuffle(order)
        window = [order[((step - start) * per * accum + i) % len(order)] for i in range(per * accum)]
        n_mb = 0
        agg = {"loss": 0.0, "l_hard": 0.0, "l_soft": 0.0, "accuracies": 0.0}
        df = "delta_v_norm" if severity_mode == "normalized" else delta_field
        for mb in range(accum):
            idxs = window[mb * per:(mb + 1) * per]
            if not idxs:
                continue
            chosen, rejected, stats, _ = D.collate_pairs([pairs[i] for i in idxs], tok, tcfg["max_len"], delta_field=df)
            if chosen["input_ids"].shape[0] == 0:
                continue
            chosen, rejected = {k: v.to(device) for k, v in chosen.items()}, {k: v.to(device) for k, v in rejected.items()}
            stats = {k: v.to(device) for k, v in stats.items()}
            with autocast(cfg, device), no_cache(policy):
                pc, pr = _logps(policy, chosen), _logps(policy, rejected)
            with torch.no_grad(), autocast(cfg, device), no_cache(reference):
                rc, rr = _logps(reference, chosen), _logps(reference, rejected)
            out = cm_dpo_loss(pc, pr, rc, rr, stats["delta_v"], stats["soft_c"], stats["soft_r"], stats["hard_ok"],
                              use_margin=use_margin, use_soft=use_soft)
            (out["loss"] / accum).backward()
            n_mb += 1
            for k in agg:
                agg[k] += float(out[k])
        if n_mb == 0:
            raise RuntimeError("本步没有任何可用样本（检查 max_len 是否小于 prompt 长度）")
        if n_mb != accum:  # 部分 micro-batch 被丢弃时按实际 n_mb 归一化梯度，避免梯度被静默缩小
            scale = accum / n_mb
            for p in trainable_parameters(policy):
                if p.grad is not None:
                    p.grad.mul_(scale)
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=agg["loss"] / n_mb, l_hard=agg["l_hard"] / n_mb, l_soft=agg["l_soft"] / n_mb,
                acc=agg["accuracies"] / n_mb, grad_norm=gn, lr=sch.get_last_lr()[0], time=round(time.time() - t0, 1))
        if step % max(1, total // 10) == 0 or step == total:
            save_checkpoint(run_dir, policy, opt, sch, step)
    log.close()
    return {"steps": step, "lr": lr, "run_dir": str(run_dir)}
