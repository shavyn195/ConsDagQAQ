"""CM-DPO 两阶段训练（论文 §5.4）：Stage 1 SFT → Stage 2 CM-DPO。

Stage 2 的 policy 从 SFT checkpoint 初始化，frozen reference 即该 SFT checkpoint，
且训练目标只作用于去掉 reasoning trace 的最终计划（Alg.2 输入：SFT-init, frozen, D）。
"""
from __future__ import annotations

import math
import inspect
import time
from pathlib import Path

import torch

from common.logging_utils import RunLogger
from common.runtime import autocast
from common.modeling import enable_gradient_checkpointing, load_causal_lm, load_peft, no_cache, trainable_parameters
from common.training import epoch_slice, finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from . import data as D
from .objective import PAPER, cm_dpo_loss, sequence_logps


def _total_steps(steps: int | None, epochs: int, n: int, eff_batch: int) -> int:
    return steps if steps else epochs * math.ceil(n / eff_batch)


def supervised_window(n, step, batch, seed):
    """Keep epoch boundaries and use each example exactly once per epoch."""
    epoch, within = divmod(step, math.ceil(n / batch))
    offset = within * batch
    return epoch_slice(n, epoch * n + offset, min(batch, n - offset), seed)


def _supervised_head(model, batch):
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    labels, mask = batch["labels"], batch["response_mask"]
    options = {}
    if "logits_to_keep" in inspect.signature(base.forward).parameters:
        first = int(mask.long().argmax(dim=1).min())
        options["logits_to_keep"] = labels.size(1) - max(0, first - 1)
    logits = model(input_ids=batch["input_ids"], attention_mask=batch["attention_mask"], **options).logits
    n = logits.size(1)
    if n < labels.size(1) and mask[:, :labels.size(1)-n+1].any():
        raise ValueError("Missing supervised logits")
    return logits, labels[:, -n:], mask[:, -n:]


def backward_sft_window(cfg, model, device, encoded, per, pad_id):
    """One effective batch, one response-token denominator, including EOS and partial batches."""
    if per < 1 or not encoded or any(ex is None for ex in encoded):
        raise ValueError("Missing or overlength SFT example")
    counts = [sum(m and y != -100 for m, y in zip(ex["response_mask"][1:], ex["labels"][1:]))
              for ex in encoded]
    if not all(counts):
        raise ValueError("SFT example has no supervised response tokens")
    total = sum(counts)
    value = 0.0
    for i in range(0, len(encoded), per):
        batch = D.collate(encoded[i:i+per], pad_id)
        batch = {k: v.to(device) for k, v in batch.items()}
        with autocast(cfg, device), no_cache(model):
            loss = -sequence_logps(*_supervised_head(model, batch)).sum() / total
        loss.backward()
        value += loss.detach().item()
    return value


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
    step, t0 = start, time.time()
    while step < total:
        window = supervised_window(len(records), step, per * accum, seed)
        encoded = []
        for idx in window:
            r = records[idx]
            ex = D.encode_example(tok, r["system_prompt"], r["query"], r["target_with_trace" if trace else "target"], tcfg["max_len"])
            if ex is None:
                raise ValueError(f"Overlength CM SFT example {idx}")
            encoded.append(ex)
        loss = backward_sft_window(cfg, model, device, encoded, per, tok.pad_token_id)
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=loss, grad_norm=gn, lr=sch.get_last_lr()[0], time=round(time.time() - t0, 1))
        if step % min(50, max(1, total // 10)) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
    log.close()
    return {"steps": step, "lr": lr, "run_dir": str(run_dir)}


def _logps(model, batch) -> torch.Tensor:
    return sequence_logps(*_supervised_head(model, batch))


def run_dpo(cfg, *, data_path: str, sft_dir: str, run_dir: str, steps: int | None = None, epochs: int | None = None,
            lr: float | None = None, use_margin: bool = True, use_soft: bool = True, label: str = "cm_dpo",
            log: RunLogger | None = None, delta_field: str = "delta_v", seed: int = 0,
            severity_mode: str = "normalized") -> dict:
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
    step, t0, out = start, time.time(), {"loss": torch.tensor(0.0)}
    while step < total:
        window = supervised_window(len(pairs), step, per * accum, seed)
        n_mb = 0
        agg = {"loss": 0.0, "l_hard": 0.0, "l_soft": 0.0, "accuracies": 0.0}
        df = "delta_v_norm" if severity_mode == "normalized" else delta_field
        for mb in range(accum):
            idxs = window[mb * per:(mb + 1) * per]
            if not idxs:
                continue
            chosen, rejected, stats, dropped = D.collate_pairs([pairs[i] for i in idxs], tok, tcfg["max_len"], delta_field=df)
            if dropped:
                raise ValueError(f"Dropped {dropped} overlength CM preference pairs")
            chosen, rejected = {k: v.to(device) for k, v in chosen.items()}, {k: v.to(device) for k, v in rejected.items()}
            stats = {k: v.to(device) for k, v in stats.items()}
            with autocast(cfg, device), no_cache(policy):
                pc, pr = _logps(policy, chosen), _logps(policy, rejected)
            with torch.no_grad(), autocast(cfg, device), no_cache(reference):
                rc, rr = _logps(reference, chosen), _logps(reference, rejected)
            out = cm_dpo_loss(pc, pr, rc, rr, stats["delta_v"], stats["soft_c"], stats["soft_r"], stats["hard_ok"],
                              use_margin=use_margin, use_soft=use_soft)
            (out["loss"] * (len(idxs) / len(window))).backward()
            n_mb += 1
            for k in agg:
                agg[k] += float(out[k].detach()) * len(idxs)
        if n_mb == 0:
            raise RuntimeError("本步没有任何可用样本（检查 max_len 是否小于 prompt 长度）")
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=agg["loss"] / len(window), l_hard=agg["l_hard"] / len(window), l_soft=agg["l_soft"] / len(window),
                acc=agg["accuracies"] / len(window), grad_norm=gn, lr=sch.get_last_lr()[0], time=round(time.time() - t0, 1))
        if step % min(50, max(1, total // 10)) == 0 or step == total:
            save_checkpoint(run_dir, policy, opt, sch, step)
    log.close()
    return {"steps": step, "lr": lr, "run_dir": str(run_dir)}
