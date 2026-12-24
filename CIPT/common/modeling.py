"""模型加载与 LoRA 封装：所有精度 / 注意力实现 / 梯度检查点 / LoRA 参数均来自 DeviceConfig。"""
from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Optional

from .device_config import DeviceConfig


def _dtype(cfg: DeviceConfig):
    import torch
    return cfg.precision()


def load_tokenizer(source: str):
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(source)
    if tok.pad_token_id is None:
        tok.pad_token = tok.eos_token
    return tok


def load_causal_lm(cfg: DeviceConfig, model_key: str, *, lora_train_key: Optional[str] = None,
                    load_in_8bit: bool = False):
    """加载 backbone（pretrained 或 random-init tiny），按需挂 LoRA。返回 (model, tokenizer)。"""
    import torch
    from transformers import AutoConfig, AutoModelForCausalLM

    source = cfg.model_path(model_key)
    init = cfg.model_init(model_key)
    dtype = _dtype(cfg)
    attn = cfg.hardware.get("attn_implementation", "sdpa")

    if init == "random":
        spec = cfg.tiny_spec(model_key)
        config = AutoConfig.from_pretrained(source)
        for k, v in spec.items():
            setattr(config, k, v)
        config.torch_dtype = dtype
        with torch.device("cpu"):
            model = AutoModelForCausalLM.from_config(config)
        model = model.to(dtype)
    else:
        kwargs = {"torch_dtype": dtype, "attn_implementation": attn}
        if load_in_8bit:
            kwargs = {"load_in_8bit": True, "device_map": "auto", "attn_implementation": attn}
        elif cfg.hardware.get("low_cpu_mem_usage", True):
            kwargs["low_cpu_mem_usage"] = True
        model = AutoModelForCausalLM.from_pretrained(source, **kwargs)

    if lora_train_key:
        model = add_lora(model, cfg.lora(lora_train_key))
    tok = load_tokenizer(source)
    return model, tok


def _resolve_adapter(adapter_dir) -> Path | None:
    """接受 run_dir（权重在其 adapter/ 子目录）或直接的 adapter 目录。"""
    if adapter_dir is None:
        return None
    p = Path(adapter_dir)
    if any((root / ".checkpoint-pending" / "READY").is_file() for root in (p, p.parent)):
        raise RuntimeError(f"Unfinished checkpoint under {p}. Resume the producing stage before loading its adapter.")
    if (p / "adapter_config.json").exists():
        return p
    if (p / "adapter" / "adapter_config.json").exists():
        return p / "adapter"
    return None


def load_peft(cfg: DeviceConfig, model_key: str, adapter_dir, *, trainable: bool, lora_train_key: str | None = None):
    """用已训练好的 LoRA adapter（如 SFT checkpoint）初始化模型；trainable=False 时冻结作 reference。
    显式传了 adapter_dir 但找不到时必须报错（绝不静默退回全参 base）。"""
    from peft import PeftModel
    model, tok = load_causal_lm(cfg, model_key, lora_train_key=lora_train_key)
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    resolved = _resolve_adapter(adapter_dir)
    if resolved is not None:
        model = PeftModel.from_pretrained(base, str(resolved), is_trainable=trainable)
    elif adapter_dir is not None:
        raise FileNotFoundError(f"找不到 adapter：{adapter_dir}")
    elif not trainable:
        raise FileNotFoundError(f"找不到 adapter：{adapter_dir}")
    if not trainable:
        model.eval()
        for p in model.parameters():
            p.requires_grad_(False)
    return model, tok


def add_lora(model, lora_cfg: dict):
    from peft import LoraConfig, get_peft_model
    lora = LoraConfig(
        r=lora_cfg.get("r", 16), lora_alpha=lora_cfg.get("alpha", 32),
        lora_dropout=lora_cfg.get("dropout", 0.05),
        target_modules=list(lora_cfg.get("target_modules", ["q_proj", "v_proj"])),
        bias="none", task_type="CAUSAL_LM",
    )
    return get_peft_model(model, lora)


def trainable_parameters(model):
    return [p for p in model.parameters() if p.requires_grad]


def enable_gradient_checkpointing(model) -> None:
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    if hasattr(base, "gradient_checkpointing_enable"):
        base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    if hasattr(base, "config"):
        base.config.use_cache = False


@contextlib.contextmanager
def no_cache(model):
    base = model.get_base_model() if hasattr(model, "get_base_model") else model
    old = getattr(base.config, "use_cache", None)
    base.config.use_cache = False
    try:
        yield
    finally:
        if old is not None:
            base.config.use_cache = old
