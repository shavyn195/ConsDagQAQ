"""Exercise the real CLI ordering and cache/identity guards without GPU training."""
import copy
import importlib.util
import json
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from ciptlib.pairs import synthesize


def _cli():
    script = Path(__file__).resolve().parents[1] / "scripts" / "run_cipt.py"
    with patch.dict(sys.modules, {"_bootstrap": type(sys)("_bootstrap")}):
        spec = importlib.util.spec_from_file_location("compiled_sft_cli", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    return mod


def test_all_compiles_before_sft_and_reuses_the_same_certified_contexts():
    mod = _cli()
    events, seen = [], {}

    class Config:
        raw = {"test": "compiled_sft"}
        def resolve_device(self): return "cpu"
        def get(self, key, default=None): return default

    class Model:
        def to(self, device): return self

    def compiler(cfg, *, run_dir, **kwargs):
        events.append("compiler")
        adapter = Path(run_dir) / "adapter"
        adapter.mkdir(parents=True)
        (adapter / "adapter_config.json").write_text("{}")
        return {}

    def predict(cfg, model, tok, records):
        events.append("predict")
        out = {r["id"]: {f"c_{k}_{f}": copy.deepcopy(r[f"c_{k}"])
                        for k in ("0", "1") for f in ("explicit", "implicit")} for r in records}
        # One bad training pair must be absent from BOTH planner stages.
        out[records[-1]["id"]]["c_0_implicit"] = []
        for p in out.values():
            for key, cs in p.items():
                if key.endswith("implicit"):
                    cs.append({"type": "budget", "value": 9876})
        return out

    def planner(stage):
        def run(cfg, *, records, constraints, **kwargs):
            events.append(stage)
            assert constraints == "predicted" and records
            assert all(any(c.get("value") == 9876 for c in r["pred"]["c_0_implicit"]) for r in records)
            seen[stage] = [r["id"] for r in records]
            return {}
        return run

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp) / "run"
        data = Path(tmp) / "data"
        argv = ["run_cipt.py", "--device-config", "unused", "--stage", "all", "--n", "12",
                "--data", str(data), "--run-root", str(root)]
        stack.enter_context(patch.object(sys, "argv", argv))
        # This CLI fixture uses CPU stubs. Avoid CUDA driver initialization in set_seed.
        stack.enter_context(patch("torch.cuda.is_available", return_value=False))
        for name, replacement in {"load_device_config": lambda _: Config(), "preflight": lambda *a, **k: None,
                "run_compiler": compiler, "predict": predict, "load_peft": lambda *a, **k: (Model(), None),
                "run_planner_sft": planner("sft"), "run_cipt": planner("cipt"),
                "evaluate_planner": lambda *a, **k: {}, "evaluate_generated": lambda *a, **k: {}}.items():
            stack.enter_context(patch.object(mod, name, replacement))
        assert mod.main() == 0
        assert events == ["compiler", "predict", "sft", "cipt"]
        assert seen["sft"] == seen["cipt"] and len(seen["sft"]) == 9  # 12 minus 2 held-out minus 1 failed pair
        ident = json.loads((root / "planner_sft" / "experiment.identity.json").read_text())
        assert ident["constraints"] == "predicted" and ident["retained_ids"] == seen["sft"]
        records = synthesize(12)["pairs"]
        mod.planner_data(Config(), root, data / "pairs.jsonl", records, records[2:], records[:2], "predicted")
        assert events.count("predict") == 1  # same compiler/data cache used by later stages
        (root / "compiler" / "adapter" / "adapter_config.json").write_text('{"changed": true}')
        mod.planner_data(Config(), root, data / "pairs.jsonl", records, records[2:], records[:2], "predicted")
        assert events.count("predict") == 2
        # The same root cannot silently switch to an oracle SFT initialization.
        try:
            mod.bind_planner_sft(root, "gold", None, records[2:-1])
        except ValueError:
            pass
        else:
            raise AssertionError("Changed SFT source accepted")


def test_old_gold_sft_checkpoint_cannot_be_adopted_by_predicted_stage():
    mod = _cli()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "planner_sft").mkdir()
        (root / "planner_sft" / "trainer_state.pt").touch()
        try:
            mod.bind_planner_sft(root, "predicted", [], [])
        except ValueError:
            pass
        else:
            raise AssertionError("Legacy gold SFT silently reused")


def test_compiler_pass_resumes_only_content_matched_shards():
    import pytest
    mod = _cli()
    rows = [{"id": str(i)} for i in range(5)]
    seen = []
    def fake(cfg, model, tok, records):
        key = records[0]["id"]
        seen.append(key)
        if len(seen) == 2:
            raise RuntimeError("interrupted")
        return {r["id"]: {} for r in records}
    with tempfile.TemporaryDirectory() as d, patch.object(mod, "predict", fake):
        args = (None, None, None, rows, Path(d))
        with pytest.raises(RuntimeError):
            mod.predict_shards(*args, ["A"], 2)
        assert len(mod.predict_shards(*args, ["A"], 2)) == 5
        assert seen == ["0", "2", "2", "4"]
        mod.predict_shards(*args, ["B"], 2)
        assert seen[-3:] == ["0", "2", "4"]
