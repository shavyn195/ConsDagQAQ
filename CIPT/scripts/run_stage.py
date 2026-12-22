#!/usr/bin/env python
"""阶段编排：把 --stage 映射为具体命令序列，幂等（已完成且代码与运行参数都未变的步骤自动跳过）。

用法：python scripts/run_stage.py --stage demo|smoke|cmdpo|ccopd|cipt|eval|all --device rtx4060|local4080|a800
      [--force] [--with-teacher] [--seed N]
每个步骤在 runs/<stage>/seed<N>/<step>.done 记录 code_hash 与 cmd_hash（命令含设备配置、run-root 与 seed）；
代码、设备或参数任一变化后该步骤会重新执行，避免 4060 的完成标记误跳过 A800 的运行。
CM-DPO、CC-OPD、CIPT 各自按执行协议、设备、demo/smoke/experiment 隔离；训练输出再按 seed 隔离，数据固定 seed=0。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.preflight import code_hash  # noqa: E402

ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "cmd-dpo"), str(ROOT / "cc-opd"), str(ROOT / "cipt")])}
PY = sys.executable
PROTOCOL = "table_teacher_v4"
CMDPO_PROTOCOL = "dual_domain_v4"
DATA_SEED = 0  # 数据划分固定 seed 0；训练 seed 由 --seed 控制（多 seed 共用同一份数据切分）


def steps_for(stage: str, device: str, with_teacher: bool, seed: int) -> list[tuple[str, list[str]]]:
    dev = f"hardware/{device}/device.yaml"
    smoke = ["--steps", "8"] if stage == "smoke" else []          # smoke：planner/偏好阶段只跑 8 个 optimizer step
    compiler_smoke = ["--steps", "120"] if stage == "smoke" else []
    seed_arg = ["--seed", str(seed)]
    mode = stage if stage in ("demo", "smoke") else "experiment"
    suffix = f"{PROTOCOL}/{device}/{mode}"
    cmdpo_root = f"runs/cmdpo/{CMDPO_PROTOCOL}/{device}/{mode}/seed{seed}"
    ccopd_root = f"runs/ccopd/table_teacher_v4/{device}/{mode}/seed{seed}"
    cipt_root = f"runs/cipt/compiled_sft_v6/{device}/{mode}/seed{seed}"
    cmdpo_data_size = (["--target-pairs", "48", "--target-eval", "16"] if mode in ("demo", "smoke") else
                       ["--target-pairs", "15000", "--target-eval", "3000"])
    retail_demo = ["--retail-world", '{"products_per_category":4}'] if mode in ("demo", "smoke") else []
    cmdpo = [
        ("cmdpo_prepare", [PY, "cmd-dpo/scripts/prepare_data.py", "--device-config", dev,
                            *cmdpo_data_size, *retail_demo, "--domains", "mixed", "--seed", str(DATA_SEED)]),
        ("cmdpo_sft", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "sft",
                       "--run-root", cmdpo_root, *seed_arg, *smoke]),
        ("cmdpo_dpo", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "dpo",
                       "--run-root", cmdpo_root, *seed_arg, *smoke]),
        ("cmdpo_eval", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "eval",
                        "--run-root", cmdpo_root]),
        ("cmdpo_dpo_plain", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "dpo", "--no-margin",
                             "--no-soft", "--label", "dpo_plain", "--run-root", cmdpo_root, *seed_arg, *smoke]),
        # 普通 DPO 对照此前训练后无评测（审计第 8 条）：base/SFT/CM-DPO/DPO 四臂才构成完整对照
        ("cmdpo_eval_plain", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "eval",
                              "--eval-adapter", f"{cmdpo_root}/dpo_plain", "--label", "dpo_plain",
                              "--run-root", cmdpo_root]),
    ]
    if mode == "experiment":
        for label, options in (("cm_dpo_raw", ["--severity-mode", "raw"]), ("cm_dpo_nosoft", ["--no-soft"])):
            cmdpo += [
                (f"cmdpo_{label}", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "dpo",
                                    "--label", label, *options, "--run-root", cmdpo_root, *seed_arg]),
                (f"cmdpo_eval_{label}", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "eval",
                                         "--eval-adapter", f"{cmdpo_root}/{label}", "--label", label, "--run-root", cmdpo_root]),
            ]
    teacher = ([] if not with_teacher else
               [("ccopd_teacher", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "teacher",
                                   "--run-root", ccopd_root, *seed_arg, *smoke])])
    skip = [] if with_teacher else ["--skip-teacher"]
    ccopd = [("ccopd_prepare", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "prepare"])] + teacher + [
        ("ccopd_distill", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "distill",
                           "--run-root", ccopd_root, *skip, *seed_arg, *smoke]),
    ]
    if with_teacher:
        # vanilla OPD 必须与 CC-OPD 共用同一个独立 teacher；self-distillation 下它恒为零梯度（deviation B11 修复）
        ccopd.append(("ccopd_opd_vanilla", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "distill",
                                            "--no-shaping", "--run-root", ccopd_root, *seed_arg,
                                            *(smoke if mode != "experiment" else ["--steps", "3000"])]))
        if mode == "experiment":
            ccopd.append(("ccopd_snapshot_opd3000", [PY, "scripts/snapshot_adapter.py", "--source", f"{ccopd_root}/distill_opd",
                                                   "--out", f"{ccopd_root}/distill_opd_3000", "--step", "3000"]))
        # vanilla OPD 训练后补评测（审计第 8 条）
        ccopd.append(("ccopd_eval_opd", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                                         "--eval-adapter", f"{ccopd_root}/distill_opd_3000" if mode == "experiment" else f"{ccopd_root}/distill_opd", "--eval-label", "opd_vanilla",
                                         "--run-root", ccopd_root]))
        if mode == "experiment":
            ccopd += [
                ("ccopd_opd_saturate", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "distill",
                                        "--no-shaping", "--run-root", ccopd_root, *seed_arg, "--steps", "6000"]),
                ("ccopd_eval_opd_6000", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                                         "--eval-adapter", f"{ccopd_root}/distill_opd", "--eval-label", "opd_vanilla_6000",
                                         "--run-root", ccopd_root]),
            ]
    else:
        print("[warn] self-distillation 下 vanilla OPD 恒为零梯度，跳过该对照；如需 OPD 对照请加 --with-teacher", file=sys.stderr)
    ccopd += [
        ("ccopd_eval_base", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                             "--eval-adapter", "base", "--run-root", ccopd_root]),
        ("ccopd_eval", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                        "--eval-adapter", f"{ccopd_root}/distill_cc_opd", "--eval-label", "cc_opd", "--run-root", ccopd_root]),
    ]
    cipt = [
        ("cipt_prepare", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "prepare", "--seed", str(DATA_SEED),
                          *(["--n", "15000"] if mode == "experiment" else [])]),
        ("cipt_compiler", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "compiler",
                           "--run-root", cipt_root, *seed_arg, *compiler_smoke]),
        ("cipt_sft", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "sft",
                      "--run-root", cipt_root, *seed_arg, *smoke]),
        ("cipt_train", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "cipt",
                        "--run-root", cipt_root, *seed_arg, *smoke]),
        ("cipt_eval", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "eval",
                       "--run-root", cipt_root]),
    ]
    # Canonical-only input makes wording invariance automatic (proposal §2.3).
    ablations = [(f"cipt_{label}", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "cipt", flag,
                                     "--label", f"cipt_{label}", "--run-root", cipt_root, *seed_arg, *smoke])
                 for flag, label in (("--no-flip", "noflip"), ("--no-pair", "nopair"))]
    ablation_evals = [(f"eval_cipt_{label}", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "eval",
                                              "--label", f"cipt_{label}", "--run-root", cipt_root])
                      for label in ("noflip", "nopair")]
    if with_teacher:
        ccopd.append(("ccopd_eval_teacher", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                                            "--eval-adapter", f"{ccopd_root}/teacher", "--eval-label", "teacher",
                                            "--eval-model-key", "cc_opd.teacher", "--run-root", ccopd_root]))
    # Data and adapters cannot cross device/protocol/smoke boundaries. Data seed remains shared.
    for line, commands in (("cmdpo", cmdpo), ("ccopd", ccopd), ("cipt", cipt + ablations + ablation_evals)):
        data_dir = (f"data/processed/cipt/bounded_edits_v4/{device}/{mode}" if line == "cipt" else
                    f"data/processed/cmdpo/{CMDPO_PROTOCOL}/{device}/{mode}" if line == "cmdpo" else
                    f"data/processed/{line}/{suffix}")
        for name, cmd in commands:
            if name == "ccopd_snapshot_opd3000":
                continue
            cmd += ["--out" if name == "cmdpo_prepare" else "--data", data_dir]
            if "--seed" not in cmd:
                cmd += ["--seed", str(seed if "prepare" not in name else DATA_SEED)]
            if line == "cipt":
                cmd += ["--constraints", "predicted", "--no-inv"]
    ccopd_evals = [(name, cmd) for name, cmd in ccopd if "--stage" in cmd and cmd[cmd.index("--stage") + 1] == "eval"]
    return {
        "demo": cmdpo[:4] + ccopd + cipt,             # 本机 demo：三条线端到端最小链路
        "smoke": cmdpo[:4] + ccopd + cipt,            # 冒烟耗时取决于 compiler 收敛与硬件
        "cmdpo": cmdpo, "ccopd": ccopd, "cipt": cipt + ablations + ablation_evals,
        "eval": [(name, cmd) for name, cmd in cmdpo if name.startswith("cmdpo_eval")] + ccopd_evals + [cipt[4]] + ablation_evals,
        "all": cmdpo + ccopd + cipt + ablations + ablation_evals,
    }[stage]


def _cmd_hash(cmd: list[str]) -> str:
    """命令指纹（去掉解释器路径：4060 与服务器不同）——涵盖 device-config、run-root 与 seed 等全部参数。"""
    return hashlib.sha256(" ".join(cmd[1:]).encode()).hexdigest()[:16]


def run(step: str, cmd: list[str], stage: str, log_dir: Path, force: bool, seed: int) -> bool:
    marker = ROOT / "runs" / stage / f"seed{seed}" / f"{step}.done"
    h, ch = code_hash(), _cmd_hash(cmd)
    if marker.exists() and not force and json.loads(marker.read_text()).get("code_hash") == h \
            and json.loads(marker.read_text()).get("cmd_hash") == ch:
        print(f"[skip] {step}（已完成且代码与运行参数均未变）")
        return True
    marker.parent.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    print(f"[run ] {step}: {' '.join(cmd)}")
    t0 = time.time()
    with open(log_dir / f"{step}.log", "w", encoding="utf-8") as f:
        f.write(f"$ {' '.join(cmd)}\n")
        f.flush()
        rc = subprocess.call(cmd, cwd=ROOT, env=ENV, stdout=f, stderr=subprocess.STDOUT)
    if rc != 0:
        print((log_dir / f"{step}.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        print(f"[FAIL] {step} 退出码 {rc}（fail-fast：后续步骤不再执行）", file=sys.stderr)
        return False
    marker.write_text(json.dumps({"code_hash": h, "cmd_hash": ch, "time": time.time(), "seconds": round(time.time() - t0, 1)}))
    print(f"[done] {step}  {round(time.time() - t0, 1)}s")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["demo", "smoke", "cmdpo", "ccopd", "cipt", "eval", "all"], required=True)
    ap.add_argument("--device", choices=["rtx4060", "local4080", "a800"], required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--with-teacher", action="store_true", help="CC-OPD：先自训 GRPO-IR teacher（否则 self-distillation）")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    log_dir = ROOT / "logs" / a.stage / f"seed{a.seed}" / time.strftime("%Y%m%d-%H%M%S")
    ok = True
    for step, cmd in steps_for(a.stage, a.device, a.with_teacher, a.seed):
        ok = run(step, cmd, a.stage, log_dir, a.force, a.seed)
        if not ok:
            break
    print(f"日志目录：{log_dir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
