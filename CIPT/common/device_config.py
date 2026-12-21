"""设备配置：核心代码与硬件解耦的唯一入口。

每个设备一份 YAML（hardware/<device>/device.yaml），核心代码通过 DeviceConfig 读取
batch、序列长度、精度、LoRA、推理引擎等全部硬件相关参数；方法本身的超参数
（论文给出的 β、λ、γ 等）不放在这里，而是各方法代码里的论文默认值。

用法：
    cfg = load_device_config("hardware/a800/device.yaml")
    cfg.get("train.cmd_dpo.per_device_batch")      # 缺少必填项时抛 KeyError（fail-fast）
    cfg.model_path("cmd_dpo.backbone")              # 模型本地目录或 repo id
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]  # CIPT/
HARDWARE_DIR = ROOT / "hardware"
_MISSING = object()


@dataclass
class DeviceConfig:
    name: str
    raw: dict
    source: Path

    # ---- 通用读取 ----
    def get(self, path: str, default: Any = _MISSING, cast=None):
        """点分路径读取；默认缺失即报错，避免静默使用错误配置。"""
        cur: Any = self.raw
        for key in path.split("."):
            if not isinstance(cur, dict) or key not in cur:
                if default is _MISSING:
                    raise KeyError(f"设备配置 [{self.name}] 缺少必填项 {path}")
                return default
            cur = cur[key]
        return cast(cur) if cast else cur

    @property
    def hardware(self) -> dict:
        return self.raw.get("hardware", {})

    @property
    def requires_gpu(self) -> bool:
        return bool(self.hardware.get("require_gpu", True))

    def precision(self):
        import torch
        return {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[
            self.hardware.get("precision", "bf16")]

    def resolve_device(self):
        """auto: 有 CUDA 用 CUDA，否则 CPU（本机无卡调试用）。"""
        import torch
        want = self.hardware.get("device", "auto")
        if want == "cpu":
            return "cpu"
        if want == "cuda" or torch.cuda.is_available():
            return "cuda"
        return "cpu"

    # ---- 路径 ----
    def path(self, key: str) -> Path:
        p = self.get(f"paths.{key}")
        p = Path(os.path.expandvars(str(p)))
        return p if p.is_absolute() else (ROOT / p)

    def _model_spec(self, model_key: str) -> dict:
        """模型条目：叶子可为字符串，path / init / tiny 可写在父级以便多种角色共用。"""
        parts = model_key.split(".")
        spec = self.get(f"models.{model_key}")
        parent = self.get("models." + ".".join(parts[:-1]), default={}) if len(parts) > 1 else {}
        merged = {k: v for k, v in (parent.items() if isinstance(parent, dict) else []) if k in ("path", "init", "tiny")}
        if isinstance(spec, dict):
            merged.update(spec)
        else:
            merged["name"] = spec
        return merged

    def model_path(self, model_key: str) -> str:
        """优先用本地目录（存在才用），否则返回 HF repo id。"""
        spec = self._model_spec(model_key)
        local = spec.get("path")
        if local:
            local = Path(os.path.expandvars(local))
            if not local.is_absolute():
                local = ROOT / local
            if (local / "config.json").exists():
                return str(local)
        return spec["name"]

    def model_init(self, model_key: str) -> str:
        return self._model_spec(model_key).get("init", "pretrained")

    def tiny_spec(self, model_key: str) -> dict:
        return self._model_spec(model_key).get("tiny", {})

    def lr_scale(self, train_key: str) -> float:
        return float(self.lora(train_key).get("lr_scale", 1.0))

    def lora(self, train_key: str) -> dict:
        return self.get(f"train.{train_key}.lora", default={}, cast=dict)

    # ---- 环境 ----
    def setup_env(self) -> None:
        for k, v in self.get("env", default={}, cast=dict).items():
            os.environ.setdefault(k, str(v))
        hf_home = self.raw.get("paths", {}).get("hf_home")
        if hf_home:
            p = Path(os.path.expandvars(str(hf_home)))
            p = p if p.is_absolute() else ROOT / p
            p.mkdir(parents=True, exist_ok=True)
            os.environ["HF_HOME"] = str(p)
        os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")


def load_device_config(name_or_path: str) -> DeviceConfig:
    """接受设备名（rtx4060 / a800）或配置文件路径。"""
    p = Path(name_or_path)
    if not p.suffix:  # 只有设备名
        p = HARDWARE_DIR / name_or_path / "device.yaml"
    if not p.is_absolute():
        p = ROOT / p
    if not p.exists():
        raise FileNotFoundError(f"找不到设备配置：{p}（换卡只需在 hardware/ 下新增配置目录）")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    name = raw.get("name") or p.parent.name
    if (HARDWARE_DIR / name).exists() and p.parent.name != name:
        raise ValueError(f"配置 name={name} 与目录名 {p.parent.name} 不一致")
    cfg = DeviceConfig(name=name, raw=raw, source=p)
    cfg.setup_env()
    return cfg
