"""Prepare isolated CC teacher sensitivity runs, without editing the baseline queue."""
import argparse
import json
from pathlib import Path
import shutil

import sys
sys.path[:0] = [str(Path.cwd() / s) for s in (".", "cc-opd", "cmd-dpo")]
from common.device_config import load_device_config
from common.provenance import bind_run, fingerprint_files


def prepare(source, out, cfg, seed, arm, data):
    import torch
    from common.training import adapter_digest

    src = source / "teacher"
    baseline = json.loads((src / "experiment.identity.json").read_text(encoding="utf8"))
    if baseline["seed"] != seed or baseline["config"] != cfg.raw or baseline["protocol"] != "budget_hir_v1":
        raise ValueError("Frozen teacher identity mismatch")
    if baseline["data"] != fingerprint_files([data / f for f in ("hir.jsonl", "train.jsonl", "eval_ids.json")]):
        raise ValueError("Training data changed")
    if not (source / "ccopd_teacher.done").is_file():
        raise ValueError("Source training is incomplete")
    if arm not in ("extend200", "group8"):
        raise ValueError("Unknown sensitivity run")
    if out.resolve() == source.resolve() or source.resolve() in out.resolve().parents:
        raise ValueError("Keep diagnostic outputs outside the original run")
    state = torch.load(src / "trainer_state.pt", map_location="cpu", weights_only=False)
    if state["step"] != 100 or state["adapter_digest"] != adapter_digest(src / "adapter"):
        raise ValueError("Missing or inconsistent step 100")
    target = out / "teacher"
    bind_run(out / "origin", dict(arm=arm, seed=seed, parent=state["adapter_digest"],
                                  judge=baseline["judge"], data=baseline["data"]))
    if not target.exists() and arm == "extend200":
        # Copy the state, never link it. Resume from the exact optimizer, adapter and RNG.
        staging = out / "step100_copy"
        staging.mkdir(exist_ok=True)
        shutil.copytree(src / "adapter", staging / "adapter", dirs_exist_ok=True)
        shutil.copy2(src / "trainer_state.pt", staging / "trainer_state.pt")
        shutil.copy2(src / "experiment.identity.json", staging / "experiment.identity.json")
        if adapter_digest(staging / "adapter") != state["adapter_digest"]:
            raise ValueError("Checkpoint copy failed")
        staging.rename(target)
    return baseline


def main():
    import os
    from filelock import FileLock
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=("extend200", "group8"), required=True)
    ap.add_argument("--seed", type=int, choices=(0, 1, 2), default=0)
    ap.add_argument("--execute", action="store_true", help="Explicitly opt into a new training run")
    args = ap.parse_args()
    seed = args.seed
    source = Path(f"runs/rtx5090_v1/main/ccopd/seed{seed}")
    data = Path("data/processed/rtx5090_v1/ccopd")
    out = Path(f"runs/teacher_sensitivity_v1/{args.arm}/seed{seed}")
    cfg = load_device_config("hardware/rtx5090/device.yaml")
    out.mkdir(parents=True, exist_ok=True)
    with FileLock(str(out / "run.lock"), timeout=0):
        baseline = prepare(source, out, cfg, seed, args.arm, data)
        group, total = (4, 200) if args.arm == "extend200" else (8, 100)
        print(json.dumps(dict(out=str(out), group=group, total=total, execute=args.execute)), flush=True)
        if not args.execute:
            return
        judge = dict(model=os.getenv("CC_QWEN_MODEL", "qwen2.5-14b-awq"), endpoint=os.getenv("CC_QWEN_BASE_URL"))
        if not judge["endpoint"] or judge != baseline["judge"]:
            raise ValueError("Use the original teacher judge")
        from common.preflight import preflight
        from common.runtime import set_seed
        from ccopd.grpo import run_grpo_teacher
        from cmdpo.data import set_chat_kwargs
        cfg.raw["train"]["cc_opd"]["rollouts_per_prompt"] = group
        set_seed(seed)
        set_chat_kwargs(cfg)
        preflight(cfg, "ccopd_teacher")
        bind_run(out / "teacher", dict(baseline, config=cfg.raw))
        run_grpo_teacher(cfg, data_path=str(data / "hir.jsonl"), run_dir=str(out / "teacher"),
                         steps=total, seed=seed)


if __name__ == "__main__":
    main()
