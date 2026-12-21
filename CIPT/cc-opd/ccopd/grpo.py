"""GRPO-IR teacher 训练（论文 Table 5）：reward = 1 当且仅当全部约束满足；组内 mean/std 归一化优势。

官方 teacher checkpoint 未公开，因此提供两条路径：
  (a) 自训 GRPO-IR teacher（本模块，只用规则可验证的 ifeval_like 行）；
  (b) 降级为 self-distillation：teacher = 冻结的 student 初始权重（论文 Table 1 的 self-CC-OPD 对照）。
"""
from __future__ import annotations

import random
import time
from pathlib import Path

import torch

from common.logging_utils import RunLogger
from common.modeling import enable_gradient_checkpointing, load_causal_lm, trainable_parameters
from common.training import finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .hir import read_jsonl
from .ppo import _student_logps, rollout
from .reward import grpo_advantages, ppo_policy_loss
from .verifier import verify_response

PAPER_TEACHER = {"lr": 1e-6, "group_size": 8, "rollout_batch": 64, "warmup_steps": 20, "temperature": 0.99, "top_p": 0.99,
                 "max_steps": 500}


def run_grpo_teacher(cfg, *, data_path: str, run_dir: str, steps: int | None = None, lr: float | None = None,
                     log: RunLogger | None = None) -> dict:
    tcfg = cfg.get("train.cc_opd")
    device = cfg.resolve_device()
    model, tok = load_causal_lm(cfg, "cc_opd.teacher", lora_train_key="cc_opd")
    model.to(device).train()
    enable_gradient_checkpointing(model)
    rows = [r for r in read_jsonl(data_path) if r["kind"] == "ifeval_like"]  # 仅规则可验证行
    total = steps or int(cfg.get("demo.steps", default=0)) or PAPER_TEACHER["max_steps"]
    lr = lr or PAPER_TEACHER["lr"]
    opt = make_optimizer(trainable_parameters(model), lr, weight_decay=0.01)
    sch = warmup_constant(opt, min(PAPER_TEACHER["warmup_steps"], max(1, total // 10)), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, model, opt, sch)
    log = log or RunLogger("grpo_teacher", cfg.path("log_dir"), {"steps": total, "lr": lr, "device": cfg.name})
    micro, pad = int(tcfg["micro_batch"]), tok.pad_token_id
    group = int(tcfg["rollouts_per_prompt"])  # 正式实验按 Table 5 设为 8
    order, step, t0 = list(range(len(rows))), start, time.time()
    while step < total:
        random.Random(step).shuffle(order)
        batch_rows = [rows[i] for i in order[:int(tcfg["rollout_batch"])]]
        samples = rollout(cfg, model, tok, batch_rows, group, temperature=PAPER_TEACHER["temperature"], top_p=PAPER_TEACHER["top_p"])
        rewards = [verify_response(tok.decode(s["response_ids"], skip_special_tokens=True), s["row"]["ground_truth"], s["row"]["kind"]) for s in samples]
        keep = [i for i, r in enumerate(rewards) if r is not None]
        samples = [samples[i] for i in keep]
        if not samples:
            step += 1
            continue
        rewards = [rewards[i] for i in keep]
        group_ids = [k // group for k in range(len(samples))]
        adv_seq = grpo_advantages(torch.tensor(rewards, dtype=torch.float32), group_ids, None)
        model.eval()
        old = _student_logps(cfg, model, samples, micro, pad, grad=False)
        model.train()
        opt.zero_grad(set_to_none=True)
        loss_val, n = 0.0, 0
        for i, s in enumerate(samples):  # 逐样本反向，及时释放计算图
            new = _student_logps(cfg, model, [s], 1, pad, grad=True)[0]
            adv = adv_seq[i] * torch.ones(len(s["response_ids"]), device=device)
            o = ppo_policy_loss(new, old[i].to(device), adv, torch.ones(len(s["response_ids"]), device=device))
            (o["loss"] / len(samples)).backward()
            loss_val, n = loss_val + float(o["loss"]), n + 1
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=loss_val / max(1, n), reward=sum(rewards) / len(rewards), grad_norm=gn, time=round(time.time() - t0, 1))
        if step % max(1, total // 10) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}
