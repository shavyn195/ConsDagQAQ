"""GRPO-IR teacher 训练（论文 Table 5）：reward = 1 当且仅当全部约束满足；组内 mean/std 归一化优势。

官方 teacher checkpoint 未公开，因此提供两条路径：
  (a) 自训 GRPO-IR teacher（本模块，IFEval/IFBench + MulDimIF 表格规则行）；
  (b) 降级为 self-distillation：teacher = 冻结的 student 初始权重（论文 Table 1 的 self-CC-OPD 对照）。
"""
from __future__ import annotations

import time
from collections import Counter
from pathlib import Path

import torch

from common.logging_utils import RunLogger
from common.modeling import enable_gradient_checkpointing, load_causal_lm, trainable_parameters
from common.training import epoch_window, finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .hir import train_rows
from .ppo import _student_logps, eligible_rows, rollout
from .reward import grpo_advantages, ppo_policy_loss
from .verifier import check_response

PAPER_TEACHER = {"lr": 1e-6, "group_size": 8, "rollout_batch": 64, "ppo_batch": 256, "warmup_steps": 20,
                 "temperature": 0.99, "top_p": 0.99, "top_k": 100, "clip_low": 0.2, "clip_high": 0.27, "max_steps": 500,
                 "max_prompt_len": 2048, "max_response_len": 2048}  # Table 5：prompt/response 2048/2048


def aggregate_reward(result, mode):
    if mode not in ("ir", "cr"):
        raise ValueError("Unknown GRPO reward")
    if result is None or result["n_instr"] <= 0:
        return None
    return float(result["pass_all"]) if mode == "ir" else result["n_pass"] / result["n_instr"]


def group_diagnostics(samples, rewards, group_ids, eos):
    """Distinguish saturated and unsolved prompts from usable group contrasts."""
    if len(samples) != len(rewards) or len(samples) != len(group_ids):
        raise ValueError("Unaligned reward diagnostics")
    groups = {}
    for sample, value, gid in zip(samples, rewards, group_ids):
        groups.setdefault(gid, []).append((sample, value))
    by_kind = {}
    for group in groups.values():
        row = group[0][0]["row"]
        if any(s["row"] != row for s, _ in group):
            raise ValueError("Mixed prompts in a teacher group")
        values = [r for _, r in group]
        stats = by_kind.setdefault(row["kind"], Counter())
        stats.update(prompts=1, responses=len(group), reward_sum=sum(values),
                     mixed=int(min(values) != max(values)), all_fail=int(max(values) == 0),
                     all_pass=int(min(values) == 1),
                     missing_eos=sum(eos not in s["response_ids"] for s, _ in group))
        if len(values) == 8:
            stats["first_four_mixed"] += int(min(values[:4]) != max(values[:4]))
    return {k: dict(v) for k, v in by_kind.items()}


def supported_teacher_rows(rows):
    """Resolve scorer support before sampling. Unsupported labels are not failed answers."""
    kept, counts = [], Counter()
    for row in rows:
        supported = check_response("", row["ground_truth"], row["kind"], prompt=row["prompt"]) is not None
        counts[row["kind"] + ("/supported" if supported else "/unsupported")] += 1
        if supported:
            kept.append(row)
    if not kept:
        raise ValueError("No supported teacher rows")
    return kept, dict(counts)


def run_grpo_teacher(cfg, *, data_path: str, run_dir: str, steps: int | None = None, lr: float | None = None,
                     log: RunLogger | None = None, seed: int = 0, reward_mode="ir") -> dict:
    tcfg = cfg.get("train.cc_opd")
    device = cfg.resolve_device()
    rows, verifier_coverage = supported_teacher_rows(train_rows(data_path))
    if cfg.get("budget.hir_quotas", default=None) and len(rows) != sum(cfg.get("budget.hir_quotas").values()):
        raise RuntimeError(f"Incomplete HIR checker coverage: {verifier_coverage}")
    model, tok = load_causal_lm(cfg, "cc_opd.teacher", lora_train_key="cc_opd")
    model.to(device).train()
    enable_gradient_checkpointing(model)
    rows, coverage = eligible_rows(cfg, tok, rows)
    total = steps or int(cfg.get("demo.steps", default=0)) or PAPER_TEACHER["max_steps"]
    lr = (lr or PAPER_TEACHER["lr"]) * cfg.lr_scale("cc_opd")
    opt = make_optimizer(trainable_parameters(model), lr, weight_decay=0.0)  # Table 5 未列 weight decay → 0
    sch = warmup_constant(opt, min(PAPER_TEACHER["warmup_steps"], max(1, total // 10)), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, model, opt, sch)
    log = log or RunLogger("grpo_teacher" if reward_mode == "ir" else "grpo_cr", cfg.path("log_dir"), {"steps": total, "lr": lr, "device": cfg.name, "seed": seed,
                                                                 "sampling": "table_teacher_v5", "verifier_coverage": verifier_coverage, **coverage})
    micro, pad = int(tcfg["micro_batch"]), tok.pad_token_id
    group = int(tcfg["rollouts_per_prompt"])  # 正式实验按 Table 5 设为 8
    rb = int(tcfg.get("teacher_batch", PAPER_TEACHER["rollout_batch"]))
    response_len = int(tcfg.get("teacher_response_len", PAPER_TEACHER["max_response_len"]))
    step, t0 = start, time.time()
    while step < total:
        batch_rows = [rows[i] for i in epoch_window(len(rows), step, rb, seed)]
        samples = rollout(cfg, model, tok, batch_rows, group, temperature=PAPER_TEACHER["temperature"],
                          top_p=PAPER_TEACHER["top_p"], top_k=PAPER_TEACHER["top_k"],
                          max_new_tokens=response_len)
        def grade(s):
            text = tok.decode(s["response_ids"], skip_special_tokens=True).rsplit("</think>", 1)[-1].strip()
            row = s["row"]
            return aggregate_reward(check_response(text, row["ground_truth"], row["kind"], prompt=row["prompt"]), reward_mode)
        # Rule checkers can touch global state. Parallelize only API requests.
        from concurrent.futures import ThreadPoolExecutor
        rewards = [None] * len(samples)
        with ThreadPoolExecutor(max_workers=int(tcfg.get("judge_workers", 4))) as pool:
            pending = {i: pool.submit(grade, s) for i, s in enumerate(samples) if s["row"]["kind"] == "llm_checker"}
            for i, s in enumerate(samples):
                rewards[i] = pending[i].result() if i in pending else grade(s)
        if len(samples) != rb * group or any(r is None for r in rewards):
            raise ValueError("Incomplete teacher rollout or missing reward")
        # 过滤前先记下每条样本所属 prompt 组号，避免过滤后 k//group 重新编号导致跨组错配
        sample_groups = [k // group for k in range(len(samples))]
        keep = [i for i, r in enumerate(rewards) if r is not None and samples[i]["response_ids"]]
        samples = [samples[i] for i in keep]
        if not samples:
            raise ValueError("No verifiable teacher rollouts; inspect verifier dependencies and response budget")
        rewards = [rewards[i] for i in keep]
        group_ids = [sample_groups[i] for i in keep]
        diagnostics = group_diagnostics(samples, rewards, group_ids, tok.eos_token_id)
        adv_seq = grpo_advantages(torch.tensor(rewards, dtype=torch.float32), group_ids, None)
        old = _student_logps(cfg, model, samples, micro, pad, grad=False)
        model.train()
        # Table 5：ppo batch 256 切分更新（64×8=512 轨迹 → 2 次 optimizer step），非对称 clip 0.2/0.27、无 dual-clip
        loss_val, n = 0.0, 0
        grads = []
        mb = int(tcfg.get("teacher_mini_batch", PAPER_TEACHER["ppo_batch"]))
        for m0 in range(0, len(samples), mb):
            opt.zero_grad(set_to_none=True)
            g = samples[m0:m0 + mb]
            g_tokens = sum(len(s["response_ids"]) for s in g)
            for i0 in range(0, len(g), micro):
                chunk = g[i0:i0 + micro]
                new = _student_logps(cfg, model, chunk, micro, pad, grad=True)
                batch_loss = 0.0
                for j, s in enumerate(chunk):
                    i = m0 + i0 + j
                    adv = adv_seq[i] * torch.ones(len(s["response_ids"]), device=device)
                    o = ppo_policy_loss(new[j], old[i].to(device), adv, torch.ones(len(s["response_ids"]), device=device),
                                        clip_low=PAPER_TEACHER["clip_low"], clip_high=PAPER_TEACHER["clip_high"],
                                        clip_ratio_c=0.0)
                    batch_loss = batch_loss + o["loss"] * len(s["response_ids"]) / g_tokens
                    loss_val, n = loss_val + float(o["loss"]), n + 1
                batch_loss.backward()
            grads.append(finish_step(opt, sch))
        gn = sum(grads) / max(1, len(grads))
        step += 1
        log.log(step, trajectories=len(samples), updates=len(grads), nonzero_advantages=int(adv_seq.count_nonzero()),
                loss=loss_val / max(1, n), reward=sum(rewards) / len(rewards), grad_norm=gn,
                time=round(time.time() - t0, 1), reward_by_kind=diagnostics)
        if step % min(5, max(1, total // 10)) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
            if tcfg.get("teacher_mini_batch") and step in (total // 4, total // 2, 3 * total // 4):
                import shutil
                shutil.copytree(run_dir / "adapter", run_dir / f"milestone_{step}" / "adapter", dirs_exist_ok=True)
    log.close()
    if cfg.requires_gpu and not any(p.detach().count_nonzero().item() for n, p in model.named_parameters() if "lora_B" in n):
        raise RuntimeError("Teacher has no nonzero LoRA B weights; refusing a zero-signal OPD baseline")
    return {"steps": step, "run_dir": str(run_dir)}
