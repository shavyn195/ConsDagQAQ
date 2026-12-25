"""多 seed 复现、run_stage seed 隔离与 CC-OPD 约束子采样稳定哈希的回归测试。"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_run_stage():
    spec = importlib.util.spec_from_file_location("cipt_run_stage", ROOT / "scripts" / "run_stage.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_set_seed_reproducible():
    import torch
    from common.runtime import set_seed

    set_seed(123)
    a = torch.rand(4).tolist()
    set_seed(123)
    b = torch.rand(4).tolist()
    set_seed(124)
    c = torch.rand(4).tolist()
    assert a == b and a != c


def test_stage_seed_isolation_and_vanilla_opd_teacher():
    rs = _load_run_stage()
    self_distill = {step: cmd for step, cmd in rs.steps_for("ccopd", "a800", with_teacher=False, seed=1)}
    assert "ccopd_opd_vanilla" not in self_distill
    distill = self_distill["ccopd_distill"]
    assert "--run-root" in distill and "runs/ccopd/table_teacher_v5/a800/experiment/seed1" in " ".join(distill)
    assert "--seed" in distill and "1" in distill and "--skip-teacher" in distill
    # prepare 固定 seed 0，避免多 seed 覆盖 processed 数据
    assert self_distill["ccopd_prepare"][self_distill["ccopd_prepare"].index("--stage") + 1] == "prepare"

    with_teacher = {step: cmd for step, cmd in rs.steps_for("ccopd", "a800", with_teacher=True, seed=2)}
    assert "ccopd_teacher" in with_teacher and "ccopd_opd_vanilla" in with_teacher
    assert "--skip-teacher" not in with_teacher["ccopd_distill"]
    assert "--skip-teacher" not in with_teacher["ccopd_opd_vanilla"]
    assert "--no-shaping" in with_teacher["ccopd_opd_vanilla"]

    cmdpo = {step: cmd for step, cmd in rs.steps_for("cmdpo", "a800", with_teacher=False, seed=1)}
    assert cmdpo["cmdpo_prepare"][cmdpo["cmdpo_prepare"].index("--seed") + 1] == "0"
    assert "runs/cmdpo/dual_domain_v11/a800/experiment/seed1" in " ".join(cmdpo["cmdpo_sft"])
    assert "--target-pairs 15000 --target-eval 3000" in " ".join(cmdpo["cmdpo_prepare"])
    assert "--domains mixed" in " ".join(cmdpo["cmdpo_prepare"])
    assert "--seed" in cmdpo["cmdpo_sft"] and "1" in cmdpo["cmdpo_sft"]

    cipt = {step: cmd for step, cmd in rs.steps_for("cipt", "a800", with_teacher=False, seed=1)}
    assert "eval_cipt_noflip" in cipt and "runs/cipt/compiled_sft_v12/a800/experiment/seed1" in " ".join(cipt["cipt_noflip"])
    assert "data/processed/cipt/bounded_edits_v12/a800/experiment" in " ".join(cipt["cipt_prepare"])


def test_local4080_device_config_is_checked_in():
    import yaml
    cfg_path = ROOT / "hardware" / "local4080" / "device.yaml"
    cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert cfg["name"] == "local4080"
    assert cfg["models"]["cipt"]["compiler"] == "Qwen/Qwen3-0.6B"
    assert cfg["train"]["cipt"]["per_device_batch"] * cfg["train"]["cipt"]["grad_accum"] == 32


def test_keep_constraint_stable_across_pythonhashseed():
    """rho<1 子采样必须跨进程（不同 PYTHONHASHSEED）一致：修复内置 hash() 的不确定性。"""
    code = (
        "from ccopd.ppo import _keep_constraint\n"
        "s={'row':{'prompt':'hello world','criteria':[{},{},{},{}]},'response_ids':[1,2,3,4,5]}\n"
        "print(''.join('1' if _keep_constraint(s, ci, 0.5) else '0' for ci in range(4)))\n"
    )
    env_base = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "cc-opd"), str(ROOT / "cmd-dpo"), str(ROOT / "cipt")])}
    outs = []
    for hs in ("1", "2"):
        env = {**env_base, "PYTHONHASHSEED": hs}
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, check=True)
        outs.append(r.stdout.strip())
    assert outs[0] == outs[1] and len(outs[0]) == 4 and "1" in outs[0]
