import importlib.util
import json
from pathlib import Path
import tempfile

import pytest
import torch


def test_reporting_adapter_is_preserved_while_training_continues():
    spec = importlib.util.spec_from_file_location("snapshot_adapter", Path(__file__).resolve().parents[1] / "scripts/snapshot_adapter.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    scratch = Path(__file__).resolve().parents[1] / "runs/functional_checks"
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        source, out = Path(directory) / "run", Path(directory) / "report"
        adapter = source / "adapter"
        adapter.mkdir(parents=True)
        (adapter / "adapter_config.json").write_text('{}')
        (adapter / "weights.bin").write_bytes(b"reporting checkpoint")
        torch.save({"step": 3000}, source / "trainer_state.pt")
        mod.snapshot(source, out, 3000)
        torch.save({"step": 6000}, source / "trainer_state.pt")
        (adapter / "weights.bin").write_bytes(b"later checkpoint")
        mod.snapshot(source, out, 3000)
        assert (out / "adapter/weights.bin").read_bytes() == b"reporting checkpoint"
        assert json.loads((out / "snapshot.json").read_text())["step"] == 3000
        (out / "adapter/weights.bin").write_bytes(b"corruption")
        with pytest.raises(ValueError):
            mod.snapshot(source, out, 3000)
