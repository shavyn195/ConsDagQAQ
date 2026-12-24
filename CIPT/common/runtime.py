"""运行时设备/精度选择：唯一允许出现设备名与精度名的地方。"""
from __future__ import annotations

import torch


def autocast(cfg, device: str):
    """按设备配置的精度做 autocast（CPU 上仅用于逻辑验证）。"""
    return torch.autocast(device_type=device, dtype=cfg.precision())


def set_seed(seed: int) -> None:
    """固定 Python / NumPy / PyTorch / CUDA 随机种子（多 seed 复现实验用）。"""
    import random

    import numpy as np

    # Scorer language detection must not depend on model/training seed.
    try:
        from langdetect import DetectorFactory
        DetectorFactory.seed = 0
    except ImportError:
        pass
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
