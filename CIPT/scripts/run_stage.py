#!/usr/bin/env python
"""阶段编排：把 --stage 映射为具体命令序列，幂等（已完成且代码与运行参数都未变的步骤自动跳过）。

用法：python scripts/run_stage.py --stage demo|smoke|cmdpo|ccopd|cipt|eval|all --device rtx4060|a800
      [--force] [--with-teacher] [--seed N]
每个步骤在 runs/<stage>/<step>.done 记录 code_hash 与 cmd_hash（命令含设备配置与 seed）；
代码、设备或参数任一变化后该步骤会重新执行，避免 4060 的完成标记误跳过 A800 的运行。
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


def steps_for(stage: str, device: str, with_teacher: bool, seed: int) -> list[tuple[str, list[str]]]:
    dev = f"hardware/{device}/device.yaml"
    smoke = ["--steps", "8"] if stage == "smoke" else []          # smoke：每步只跑 8 个 optimizer step
    cmdpo = [
        ("cmdpo_prepare", [PY, "cmd-dpo/scripts/prepare_data.py", "--device-config", dev, "--seed", str(seed)]),
        ("cmdpo_sft", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "sft", *smoke]),
        ("cmdpo_dpo", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "dpo", *smoke]),
        ("cmdpo_eval", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "eval"]),
        ("cmdpo_dpo_plain", [PY, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config", dev, "--stage", "dpo", "--no-margin",
                             "--no-soft", "--label", "dpo_plain", *smoke]),
    ]
    teacher = ([] if not with_teacher else
               [("ccopd_teacher", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "teacher", *smoke])])
    skip = [] if with_teacher else ["--skip-teacher"]
    ccopd = [("ccopd_prepare", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "prepare"])] + teacher + [
        ("ccopd_distill", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "distill", *skip, *smoke]),
        ("ccopd_opd_vanilla", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "distill", "--no-shaping",
                                "--skip-teacher", *smoke]),
        ("ccopd_eval_base", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval", "--eval-adapter", "base"]),
        ("ccopd_eval", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                        "--eval-adapter", "runs/ccopd/distill_cc_opd", "--eval-label", "cc_opd"]),
    ]
    cipt = [
        ("cipt_prepare", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "prepare", "--seed", str(seed)]),
        ("cipt_compiler", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "compiler", *smoke]),
        ("cipt_sft", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "sft", *smoke]),
        ("cipt_train", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "cipt", *smoke]),
        ("cipt_eval", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "eval"]),
    ]
    ablations = [(f"cipt_{label}", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "cipt", flag,
                                     "--label", f"cipt_{label}", *smoke])
                 for flag, label in (("--no-flip", "noflip"), ("--no-inv", "noinv"), ("--no-pair", "nopair"))]
    return {
        "demo": cmdpo[:4] + ccopd + cipt,             # 本机 4060：三条线端到端最小 demo
        "smoke": cmdpo[:4] + ccopd + cipt,            # A800：≤30 分钟冒烟
        "cmdpo": cmdpo, "ccopd": ccopd, "cipt": cipt + ablations,
        "eval": [cmdpo[3], cipt[-1]],
        "all": cmdpo + ccopd + cipt + ablations,
    }[stage]


def _cmd_hash(cmd: list[str]) -> str:
    """命令指纹（去掉解释器路径：4060 与服务器不同）——涵盖 device-config 与 seed 等全部参数。"""
    return hashlib.sha256(" ".join(cmd[1:]).encode()).hexdigest()[:16]


def run(step: str, cmd: list[str], stage: str, log_dir: Path, force: bool) -> bool:
    marker = ROOT / "runs" / stage / f"{step}.done"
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
    ap.add_argument("--device", choices=["rtx4060", "a800"], required=True)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--with-teacher", action="store_true", help="CC-OPD：先自训 GRPO-IR teacher（否则 self-distillation）")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    log_dir = ROOT / "logs" / a.stage / time.strftime("%Y%m%d-%H%M%S")
    ok = True
    for step, cmd in steps_for(a.stage, a.device, a.with_teacher, a.seed):
        ok = run(step, cmd, a.stage, log_dir, a.force)
        if not ok:
            break
    print(f"日志目录：{log_dir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
