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
from common.provenance import file_sha256
from common.preflight import code_hash  # noqa: E402

ENV = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "cmd-dpo"), str(ROOT / "cc-opd"), str(ROOT / "cipt")])}
ENV.setdefault("PYTHONUTF8", "1")
ENV.setdefault("NLTK_DATA", str(ROOT / "third_party/nltk_data"))
if sys.platform == "win32":
    ENV["PYTHONPATH"] = str(ROOT / "scripts/windows_sdpa") + os.pathsep + ENV["PYTHONPATH"]
PY = sys.executable
PROTOCOL = "table_teacher_v5"
CMDPO_PROTOCOL = "dual_domain_v11"
DATA_SEED = 0  # 数据划分固定 seed 0；训练 seed 由 --seed 控制（多 seed 共用同一份数据切分）


def steps_for(stage: str, device: str, with_teacher: bool, seed: int) -> list[tuple[str, list[str]]]:
    dev = f"hardware/{device}/device.yaml"
    smoke = ["--steps", "8"] if stage in ("smoke", "demo") else []          # smoke：planner/偏好阶段只跑 8 个 optimizer step
    compiler_smoke = ["--steps", "160"] if stage in ("smoke", "demo") else []
    seed_arg = ["--seed", str(seed)]
    mode = stage if stage in ("demo", "smoke") else "experiment"
    suffix = f"{PROTOCOL}/{device}/{mode}"
    cmdpo_root = f"runs/cmdpo/{CMDPO_PROTOCOL}/{device}/{mode}/seed{seed}"
    ccopd_root = f"runs/ccopd/table_teacher_v5/{device}/{mode}/seed{seed}"
    cipt_root = f"runs/cipt/compiled_sft_v12/{device}/{mode}/seed{seed}"
    cmdpo_data_size = (["--target-pairs", "48", "--target-eval", ("4" if mode == "demo" else "16")] if mode in ("demo", "smoke") else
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
    distill_label = "cc_opd" if with_teacher else "self_cc_opd"
    ccopd += [
        ("ccopd_eval_base", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                             "--eval-adapter", "base", "--run-root", ccopd_root]),
        ("ccopd_eval", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                        "--eval-adapter", f"{ccopd_root}/distill_{distill_label}", "--eval-label", distill_label, "--run-root", ccopd_root]),
    ]
    cipt = [
        ("cipt_prepare", [PY, "cipt/scripts/run_cipt.py", "--device-config", dev, "--stage", "prepare", "--seed", str(DATA_SEED),
                          "--n", "15000" if mode == "experiment" else "30"]),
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
    for label, args in (
        ("nosft", ["--lam-sft", "0"]),
        ("dpo", ["--method", "dpo", "--beta", "0.1", "--lam-sft", "0"]),
        ("random_dpo", ["--method", "random_dpo", "--beta", "0.1", "--lam-sft", "0"]),
        ("cm_dpo", ["--method", "cm_dpo", "--beta", "0.1", "--lam-sft", "0"]),
        ("self_cc_opd", ["--method", "self_cc_opd", "--lam-sft", "0"]),
    ):
        arm = f"cipt_{label}"
        ablations.append((arm, [*cipt[3][1], "--label", arm, *args]))
        ablation_evals.append(("eval_" + arm, [*cipt[4][1], "--label", arm]))
    if with_teacher:
        ccopd.append(("ccopd_eval_teacher", [PY, "cc-opd/scripts/run_cc_opd.py", "--device-config", dev, "--stage", "eval",
                                            "--eval-adapter", f"{ccopd_root}/teacher", "--eval-label", "teacher",
                                            "--eval-model-key", "cc_opd.teacher", "--run-root", ccopd_root]))
    # Data and adapters cannot cross device/protocol/smoke boundaries. Data seed remains shared.
    for line, commands in (("cmdpo", cmdpo), ("ccopd", ccopd), ("cipt", cipt + ablations + ablation_evals)):
        data_dir = (f"data/processed/cipt/bounded_edits_v12/{device}/{mode}" if line == "cipt" else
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
    if mode == "demo" and device == "rtx4060":
        # The tiny backbone needs a few passes to learn edit / plan syntax.
        # Keep the short 8-step probe and all formal checkpoints separate.
        for name, cmd in cmdpo + cipt:
            suffix = "/rtx4060/demo_v3" if name.startswith("cmdpo_") else "/rtx4060/demo_v2"
            cmd[:] = [arg.replace("/rtx4060/demo", suffix) for arg in cmd]
            if name in ("cipt_sft", "cmdpo_sft"):
                cmd[cmd.index("--steps") + 1] = "48" if name == "cipt_sft" else "24"
            if name in ("cipt_sft", "cipt_train", "cipt_eval", "cmdpo_sft"):
                cmd += ["--sft-lr", "0.00015"]
    if mode in ("demo", "smoke"):
        for name, cmd in ccopd:
            if name.startswith("ccopd_eval"):
                cmd.extend(["--eval-limit", "4", "--eval-tokens", "96"])
            elif device == "a800" and name in ("ccopd_teacher", "ccopd_distill", "ccopd_opd_vanilla"):
                cmd.extend(["--short-probe"])
    return {
        "demo": cmdpo[:6] + ccopd + cipt,             # 本机 demo：三条线端到端最小链路
        "smoke": cmdpo[:6] + ccopd + cipt,            # 冒烟耗时取决于 compiler 收敛与硬件
        "cmdpo": cmdpo, "ccopd": ccopd, "cipt": cipt + ablations + ablation_evals,
        "eval": [(name, cmd) for name, cmd in cmdpo if name.startswith("cmdpo_eval")] + ccopd_evals + [cipt[4]] + ablation_evals,
        "all": cmdpo + ccopd + cipt + ablations + ablation_evals,
    }[stage]


def _cmd_hash(cmd: list[str]) -> str:
    """Hash the interpreter and all argument boundaries."""
    return hashlib.sha256(json.dumps(cmd, ensure_ascii=False).encode()).hexdigest()[:16]


def expected_outputs(step, cmd):
    def arg(key, default=None):
        return cmd[cmd.index(key) + 1] if key in cmd else default
    if cmd[1].endswith("frozen_proposals.py"):
        return [ROOT / arg("--out") / name for name in ("pairs.jsonl", "experiment.identity.json", "stats.json")]
    if step == "cipt_coupled_prepare":
        return [ROOT / arg("--out") / name for name in ("pairs.jsonl","stats.json","original_matched.jsonl")]
    if step in ("cipt_challenge_audit","cipt_coupled_audit","cipt_compare_caps"):
        return [ROOT / arg("--out")]
    if step in ("cipt_challenge","cipt_coupled"):
        out = ROOT / arg("--out")
        ks = cmd[cmd.index("--budgets")+1:cmd.index("--arms")]
        arms = cmd[cmd.index("--arms")+1:]
        return [out / "summary.json", *[out/arm/variant/file for arm in arms
                for variant in ("original", "rephrased") for file in ["preference.json",*[f"generated_{k}.json" for k in ks]]]]
    if step.endswith("_generate") or step.endswith("_score"):
        return [ROOT / arg("--out") / ("responses.jsonl" if step.endswith("_generate") else "metrics.json")]
    if step == "cipt_release_prepare":
        return [ROOT / arg("--out") / p for p in ("pairs.jsonl", "stats.json")]
    if step in ("cmdpo_prepare", "ccopd_prepare", "cipt_prepare"):
        files = {"cmdpo_prepare": ["pairs.jsonl", "sft.jsonl", "eval.jsonl", "manifest.json"],
                 "ccopd_prepare": ["train.jsonl", "eval_ids.json", "hir.jsonl"] + ([] if "--full-hir" in cmd else ["eval.jsonl"]),
                 "cipt_prepare": ["pairs.jsonl"]}[step]
        return [ROOT / arg("--data", arg("--out")) / name for name in files]
    if step == "ccopd_snapshot_opd3000":
        return [ROOT / arg("--out") / "snapshot.json", ROOT / arg("--out") / "adapter/adapter_model.safetensors"]
    if "--run-root" not in cmd:
        return []
    root, stage = ROOT / arg("--run-root"), arg("--stage")
    if stage == "eval":
        if "run_cipt.py" in cmd[1]:
            arms = [arg("--label")] if "--label" in cmd else ["planner_sft", "cipt"]
            symbolic = [root / "eval" / f"symbolic_{view}.json" for view in ("gold", "predicted")] if "cipt" in arms else []
            return symbolic + [root / "eval" / f"{a}_{view}{suffix}.json" for a in arms
                    for view in ("predicted", "gold") for suffix in ("", "_generated")]
        if "run_cc_opd.py" in cmd[1]:
            return [root / ("eval_" + arg("--eval-label", "base") + ".json")]
        label = arg("--label", "cm_dpo")
        return [root / label / f"eval_{a}.json" for a in ([label] if "--eval-adapter" in cmd else ["base", "sft", label])]
    arm = {"compiler": "compiler", "cipt": arg("--label", "cipt"), "teacher": "grpo_cr" if arg("--teacher-reward") == "cr" else "teacher",
           "distill": ("distill_topk_" + arg("--topk-loss") if "--topk-loss" in cmd else
                       "distill_opd" if "--no-shaping" in cmd else
                       "distill_self_cc_opd" if "--skip-teacher" in cmd else "distill_cc_opd"),
           "sft": "planner_sft" if "run_cipt.py" in cmd[1] else "sft", "dpo": arg("--label", "cm_dpo")}.get(stage)
    if stage == "distill" and arg("--distill-teacher") == "cr":
        arm += "_from_cr"
    return [root / arm / p for p in ("trainer_state.pt", "adapter/adapter_model.safetensors", "adapter/adapter_config.json")] if arm else []


def artifact_hashes(paths, *, allow_empty=False):
    out = {}
    for path in paths:
        if not path.is_file() or (not path.stat().st_size and not allow_empty):
            return None
        with path.open("rb") as stream:
            out[str(path)] = file_sha256(stream).hexdigest()
    return out


def dependency_files(step, cmd):
    def arg(key):
        return cmd[cmd.index(key) + 1] if key in cmd else None

    files = []
    if step == "cipt_release_prepare":
        files.append(ROOT / arg("--data") / "pairs.jsonl")
    if step.endswith("_score"):
        files += [ROOT / arg("--out") / p for p in ("responses.jsonl","experiment.identity.json")]
    if step.endswith(("_score","_generate")):
        files.append(ROOT / arg("--data"))
    if arg("--data") and arg("--stage") in ("sft","dpo","cipt","compiler","teacher","distill","eval"):
        files.extend(sorted((ROOT / arg("--data")).glob("*.json*")))
    if step in ("cipt_challenge_audit","cipt_coupled_audit"):
        folder = ROOT / arg("--folder")
        files.extend([folder / "summary.json", ROOT / arg("--data") / "pairs.jsonl",
                      *sorted(folder.glob("*/*/generated_*.json"))])
    if step == "cipt_compare_caps":
        files.extend(ROOT / arg(key) / "audit.json" for key in ("--original", "--stress"))
    adapters = [ROOT / arg(key) for key in ("--adapter","--eval-adapter") if arg(key) and arg(key)!="base"]
    if arg("--run-root"):
        root, task = ROOT / arg("--run-root"), arg("--stage")
        if step in ("cipt_challenge","cipt_coupled"):
            files.extend(ROOT / arg(flag) / "pairs.jsonl" for flag in ("--training-data","--eval-data"))
            adapters.extend(root / arm for arm in ["compiler", *cmd[cmd.index("--arms")+1:]])
        if task == "dpo" or (task=="eval" and cmd[1].endswith("run_cm_dpo.py") and not arg("--eval-adapter")):
            adapters.append(root / "sft")
            if task == "eval":
                adapters.append(root / (arg("--label") or "cm_dpo"))
        if task == "distill" and "--skip-teacher" not in cmd:
            adapters.append(root / ("grpo_cr" if arg("--distill-teacher") == "cr" else "teacher"))
        if cmd[1].endswith("run_cipt.py") and task in ("sft","cipt","eval"):
            adapters.append(root / "compiler")
            if task != "sft":
                adapters.append(root / "planner_sft")
            if task == "eval":
                adapters.append(root / (arg("--label") or "cipt"))
    for folder in adapters:
        files.extend(folder / "adapter" / f for f in ("adapter_config.json","adapter_model.safetensors"))
    return files


def run(step: str, cmd: list[str], stage: str, log_dir: Path, force: bool, seed: int) -> bool:
    marker = ROOT / "runs" / stage / f"seed{seed}" / f"{step}.done"
    # A done marker is a hint. Lost outputs in a new container require re-execution.
    outputs = expected_outputs(step, cmd)
    h, ch = code_hash(), _cmd_hash(cmd)
    partial = any((p.parent / ".checkpoint-pending/READY").exists() for p in outputs)
    deps = artifact_hashes(dependency_files(step, cmd), allow_empty=True)
    if outputs and not partial and marker.exists() and not force and deps is not None:
        try:
            done = json.loads(marker.read_text(encoding="utf8"))
        except json.JSONDecodeError:
            done = {}
        if (done.get("code_hash") == h and done.get("cmd_hash") == ch and done.get("inputs") == deps
                and done.get("outputs") and done["outputs"] == artifact_hashes(outputs)):
            print(f"[skip] {step} (verified inputs and outputs)")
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
    if any(not p.is_file() or not p.stat().st_size for p in outputs):
        print(f"[FAIL] {step} exited without all expected artifacts", file=sys.stderr)
        return False
    tmp = marker.with_suffix(".pending")
    tmp.write_text(json.dumps({"code_hash": h, "cmd_hash": ch, "inputs": deps,
                               "outputs": artifact_hashes(outputs), "time": time.time(), "seconds": round(time.time() - t0, 1)}))
    tmp.replace(marker)
    print(f"[done] {step}  {round(time.time() - t0, 1)}s")
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["demo", "smoke", "cmdpo", "ccopd", "cipt", "eval", "all"], required=True)
    ap.add_argument("--device", choices=["rtx4060", "local4080", "a800"], required=True)
    ap.add_argument("--force", action="store_true")
    teachers = ap.add_mutually_exclusive_group()
    teachers.add_argument("--with-teacher", dest="with_teacher", action="store_true")
    teachers.add_argument("--self-distill", dest="with_teacher", action="store_false")
    ap.set_defaults(with_teacher=True)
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
