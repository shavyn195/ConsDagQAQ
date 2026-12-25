"""训练循环的通用件：优化器、调度、梯度累积、checkpoint（只存 LoRA adapter + optimizer state）。"""
from __future__ import annotations

import hashlib
import json
import math
import os
import random
import numpy as np
from pathlib import Path

import torch
from .provenance import file_sha256


def epoch_window(n_items: int, step: int, span: int, seed: int = 0) -> list[int]:
    """第 step 步（绝对步号）的样本索引：每个 epoch 只洗一次牌并顺序遍历，跨 epoch 无缝衔接。
    排列由 (epoch, seed) 确定性生成，可从 step 重建，checkpoint 恢复后无需额外状态。
    旧实现"每步重洗+滑窗"一轮只能覆盖约 63% 样本（泊松近似），此为修复。"""
    if n_items <= 0 or span <= 0 or step < 0:
        raise ValueError("epoch_window requires n_items > 0, span > 0 and step >= 0")
    return epoch_slice(n_items, step * span, span, seed)


def epoch_slice(n_items: int, offset: int, span: int, seed: int = 0) -> list[int]:
    """A contiguous slice of a deterministic shuffled-epoch stream, by sample offset."""
    if n_items <= 0 or span < 0 or offset < 0:
        raise ValueError("invalid epoch stream slice")
    epoch, pos = divmod(offset, n_items)

    def perm(e):
        order = list(range(n_items))
        random.Random(e + seed * 1_000_003).shuffle(order)
        return order

    idx = []
    while len(idx) < span:
        idx.extend(perm(epoch)[pos:pos + span - len(idx)])
        epoch, pos = epoch + 1, 0
    return idx


def make_optimizer(params, lr: float, weight_decay: float = 0.0, betas=(0.9, 0.999)) -> torch.optim.Optimizer:
    return torch.optim.AdamW([p for p in params if p.requires_grad], lr=lr, betas=betas, weight_decay=weight_decay)


def warmup_constant(optimizer, warmup_steps: int, total_steps: int):
    """线性 warmup 后恒定学习率（论文未说明 scheduler；见 deviation_log）。"""
    warmup_steps = max(0, min(warmup_steps, total_steps))

    def f(step):
        return (step + 1) / warmup_steps if warmup_steps and step < warmup_steps else 1.0
    return torch.optim.lr_scheduler.LambdaLR(optimizer, f)


def _finish_checkpoint(run_dir: Path) -> None:
    """Finish a fully staged write after an interruption, state file last."""
    pending = run_dir / ".checkpoint-pending"
    ready = pending / "READY"
    if not ready.is_file():
        return
    (run_dir / "adapter").mkdir(exist_ok=True)
    for source in sorted((pending / "adapter").glob("*")):
        os.replace(source, run_dir / "adapter" / source.name)
    if (pending / "trainer_state.pt").exists():
        os.replace(pending / "trainer_state.pt", run_dir / "trainer_state.pt")
    ready.unlink()


def adapter_digest(folder: Path) -> str:
    """Bind each optimizer/RNG state to the exact staged adapter, including its config."""
    h = hashlib.sha256()
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix in (".bin", ".safetensors", ".json"):
            h.update(path.name.encode("utf-8"))
            with path.open("rb") as stream:
                h.update(file_sha256(stream).digest())
    return h.hexdigest()


def save_checkpoint(run_dir: Path, model, optimizer, scheduler, step: int, extra: dict | None = None) -> None:
    """保存 LoRA adapter + 优化器/调度器状态；只存 adapter，不存全参。"""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    target = model if hasattr(model, "peft_config") else model.get_base_model()
    _finish_checkpoint(run_dir)
    pending = run_dir / ".checkpoint-pending"
    pending.mkdir(exist_ok=True)
    target.save_pretrained(pending / "adapter")
    # PEFT serializes the set of LoRA targets in process-dependent order.
    # Stabilize this unordered field only, before binding weights to optimizer state.
    config_path = pending / "adapter" / "adapter_config.json"
    if config_path.is_file():
        config = json.loads(config_path.read_text(encoding="utf-8"))
        if isinstance(config.get("target_modules"), list):
            config["target_modules"].sort()
            config_path.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n",
                                   encoding="utf-8", newline="\n")
    tmp = pending / "trainer_state.pt"
    torch.save({"step": step, "adapter_digest": adapter_digest(pending / "adapter"), "optimizer": optimizer.state_dict(), "scheduler": scheduler.state_dict() if scheduler else None,
                "rng": {"python": random.getstate(), "torch": torch.get_rng_state(),
                        "cuda": torch.cuda.get_rng_state_all() if torch.cuda.is_available() else None,
                        "numpy": np.random.get_state()},
                "extra": extra or {}}, tmp)
    (pending / "READY").touch()
    _finish_checkpoint(run_dir)


def _adapter_weights(adapter_dir: Path):
    """读取 adapter 权重（peft 默认存 safetensors，旧版存 .bin）；不存在时返回 None。"""
    st = adapter_dir / "adapter_model.safetensors"
    if st.exists():
        from safetensors.torch import load_file
        return load_file(str(st))
    bin_ = adapter_dir / "adapter_model.bin"
    return torch.load(bin_, map_location="cpu") if bin_.exists() else None


def load_checkpoint(run_dir: Path, model, optimizer=None, scheduler=None, map_location=None) -> int:
    """恢复 LoRA adapter 与训练状态，返回已完成的 step（无可恢复内容时返回 0）。"""
    run_dir = Path(run_dir)
    _finish_checkpoint(run_dir)
    if not (run_dir / "trainer_state.pt").exists():
        if (run_dir / "adapter" / "adapter_config.json").exists():
            raise RuntimeError(f"Orphan adapter without optimizer state in {run_dir}")
        return 0
    state = torch.load(run_dir / "trainer_state.pt", map_location=map_location or "cpu", weights_only=False)
    if "adapter_digest" in state and state["adapter_digest"] != adapter_digest(run_dir / "adapter"):
        raise RuntimeError(f"Checkpoint adapter/state mismatch: {run_dir}")
    if hasattr(model, "peft_config"):
        weights = _adapter_weights(run_dir / "adapter")
        if weights is None:
            raise FileNotFoundError(f"trainer_state.pt 存在但缺少 adapter 权重：{run_dir / 'adapter'}")
        from peft.utils import set_peft_model_state_dict
        set_peft_model_state_dict(model, weights)
    if optimizer and state.get("optimizer"):
        optimizer.load_state_dict(state["optimizer"])
    if scheduler and state.get("scheduler"):
        scheduler.load_state_dict(state["scheduler"])
    if rng := state.get("rng"):
        random.setstate(rng["python"])
        np.random.set_state(rng["numpy"])
        torch.set_rng_state(rng["torch"].cpu())
        if rng["cuda"] is not None and torch.cuda.is_available():
            torch.cuda.set_rng_state_all([s.cpu() for s in rng["cuda"]])
    return int(state.get("step", 0))


def finish_step(optimizer, scheduler, max_grad_norm: float = 1.0) -> float:
    """梯度裁剪 → optimizer.step → 调度 → 清零。返回裁剪前的梯度范数；NaN/Inf 时中止，避免损坏训练状态。"""
    params = [p for g in optimizer.param_groups for p in g["params"]]
    gn = float(torch.nn.utils.clip_grad_norm_(params, max_grad_norm)) if any(p.grad is not None for p in params) else 0.0
    bad = math.isnan(gn) or math.isinf(gn)
    if bad:
        optimizer.zero_grad(set_to_none=True)
        raise FloatingPointError(f"Non-finite gradient norm {gn}; update aborted")
    optimizer.step()
    if scheduler:
        scheduler.step()
    optimizer.zero_grad(set_to_none=True)
    return gn
