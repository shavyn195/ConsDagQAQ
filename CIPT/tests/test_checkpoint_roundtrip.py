"""checkpoint 往返：保存 adapter + optimizer 状态后，重新加载必须恢复权重与 step（防回归：peft 默认存 safetensors）。"""
import sys
import tempfile
from pathlib import Path

import torch
from torch import nn
from peft import LoraConfig, get_peft_model

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.training import finish_step, load_checkpoint, save_checkpoint  # noqa: E402


class _Net(nn.Module):
    def __init__(self):
        super().__init__()
        self.fc = nn.Linear(8, 4)

    def forward(self, x):
        return self.fc(x)


def _make():
    torch.manual_seed(0)
    model = get_peft_model(_Net(), LoraConfig(r=4, lora_alpha=8, target_modules=["fc"]))
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=1e-2)
    return model, opt


def test_checkpoint_roundtrip_restores_adapter_and_state():
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        model, opt = _make()
        for _ in range(3):
            model(torch.randn(4, 8)).sum().backward()
            finish_step(opt, None)
        save_checkpoint(tmp, model, opt, None, step=3)
        assert (tmp / "adapter" / "adapter_model.safetensors").exists()
        assert not (tmp / "adapter" / "adapter_model.bin").exists()
        trained = {k: v.clone() for k, v in model.state_dict().items()}
        fresh, opt2 = _make()
        assert load_checkpoint(tmp, fresh, opt2) == 3
        for k, v in fresh.state_dict().items():
            assert torch.allclose(v, trained[k]), k
        # 没有 checkpoint 时返回 0
        assert load_checkpoint(tmp / "empty", fresh) == 0


def test_adapter_dir_resolution():
    from common.modeling import _resolve_adapter
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        assert _resolve_adapter(tmp) is None
        (tmp / "adapter").mkdir()
        assert _resolve_adapter(tmp) is None
        (tmp / "adapter" / "adapter_config.json").write_text("{}")
        assert _resolve_adapter(tmp) == tmp / "adapter"


def test_recovery_from_interruption_after_only_adapter_commit():
    import os
    from unittest.mock import patch
    import pytest
    import random
    import numpy as np
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        model, opt = _make()
        save_checkpoint(root, model, opt, None, step=1)
        model(torch.randn(4, 8)).sum().backward()
        finish_step(opt, None)
        replace = os.replace
        def interrupted(src, dest):
            if Path(dest).name == "trainer_state.pt":
                raise OSError("simulated interruption")
            return replace(src, dest)
        with patch("common.training.os.replace", side_effect=interrupted), pytest.raises(OSError):
            save_checkpoint(root, model, opt, None, step=2)
        expected = (random.random(), np.random.rand(), torch.rand(1).item())
        fresh, opt2 = _make()
        assert load_checkpoint(root, fresh, opt2) == 2
        assert expected == (random.random(), np.random.rand(), torch.rand(1).item())
        assert not (root / ".checkpoint-pending/READY").exists()
        assert all(torch.allclose(v, model.state_dict()[k]) for k, v in fresh.state_dict().items())
