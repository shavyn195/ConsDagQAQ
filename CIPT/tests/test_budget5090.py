from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
from run_5090 import build, CFG, LINES
from common.device_config import load_device_config


def test_budget_plan():
    cfg = load_device_config(CFG)
    plan = build(cfg, LINES, [0,1,2], "tok")
    assert sum(n.endswith("_prepare") for _,_,n,_ in plan) == 3
    for seed in range(3):
        by_name = {n: cmd for _, s, n, cmd in plan if s == seed}
        for n, expected in (("ccopd_teacher",100),("ccopd_distill",200),("ccopd_opd_vanilla",200)):
            cmd = by_name[n]
            assert cmd[cmd.index("--steps")+1] == str(expected)
            assert "--skip-teacher" not in cmd
            assert ("--no-shaping" in cmd) == (n == "ccopd_opd_vanilla")
        assert f"runs/rtx5090_v1/main/ccopd/seed{seed}/distill_opd" in by_name["ccopd_eval_opd"]
        assert "ccopd_opd_saturate" not in by_name
        assert "predicted" in by_name["cipt_train"]
        assert "--no-flip" in by_name["cipt_noflip"]
        assert "--no-pair" in by_name["cipt_nopair"]
        assert "--no-margin" in by_name["cmdpo_dpo_plain"]
    assert cfg.get("train.cc_opd.rollout_chunk") * cfg.get("train.cc_opd.rollouts_per_prompt") == 8


def test_budget_probe_and_real_sources_are_isolated():
    cfg = load_device_config(CFG)
    cmds = {n: cmd for _,_,n,cmd in build(cfg, LINES,[1],"tok", "verified", True, True)}
    assert "cmdpo_prepare" not in cmds and "verified" in cmds["cmdpo_sft"]
    assert cmds["cipt_prepare"][1].endswith("frozen_proposals.py")
    assert "gold" in cmds["cipt_train"]
    for n, cmd in cmds.items():
        if not n.endswith("_prepare"):
            assert "/probe/" in cmd[cmd.index("--run-root")+1]
            assert cmd[cmd.index("--steps")+1] == "2"
    assert "runs/rtx5090_v1/probe/rtmed/seed1" in cmds["cmdpo_dpo"]


def test_budget_hir_no_prompt_overlap(monkeypatch):
    import prepare_hir_budget as hir
    class Config:
        def get(self, k):
            return {"budget": dict(hir_seed=3, hir_quotas={"ifeval_like": 2}, hir_eval=1, student_steps=1),
                    "train.cc_opd.rollout_batch": 2, "train.cc_opd.max_prompt_len": 10}[k]
    monkeypatch.setattr(hir, "encode_prompt", lambda tok, p: list(p))
    monkeypatch.setattr(hir, "build_cf_instruction", lambda p, c, i: p[:-1])
    rows = [{"kind":"ifeval_like", "prompt":str(i//2), "id":str(i), "criteria":["1"]} for i in range(52)]
    train, held, _ = hir.select(rows, Config(), None)
    assert len({r["prompt"] for r in train+held}) == 3
    assert {r["prompt"] for r in train+held}.isdisjoint(r["prompt"] for r in rows[-32:])
    with pytest.raises(ValueError):
        hir.select(rows[-32:], Config(), None)
