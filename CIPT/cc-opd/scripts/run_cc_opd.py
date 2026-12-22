#!/usr/bin/env python
"""CC-OPD 入口：准备数据 / 自训 GRPO-IR teacher（可选）/ CC-OPD 或 vanilla OPD 蒸馏。

  python cc-opd/scripts/run_cc_opd.py --device-config hardware/rtx4060/device.yaml --stage prepare|teacher|distill|all
      [--no-shaping] [--lam 2] [--c 5] [--rho 1] [--steps N]
"""
import argparse
import json
import sys
from pathlib import Path

import _bootstrap  # noqa: F401
from ccopd.hir import hir_stats, load_hir, write_split
from common.device_config import load_device_config
from common.preflight import preflight
from common.provenance import bind_run, fingerprint_files
from common.runtime import set_seed

ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw" / "cc_opd" / "hir" / "HIR_trainv1.jsonl"
PROCESSED = ROOT / "data" / "processed" / "ccopd" / "table_teacher_v4"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--stage", choices=["prepare", "teacher", "distill", "eval", "all"], default="all")
    ap.add_argument("--run-root", default="runs/ccopd/shuffled_epochs_v3")
    ap.add_argument("--data", default=str(PROCESSED), help="固化的 HIR train/eval 切分目录")
    ap.add_argument("--eval-model-key", choices=["cc_opd.student", "cc_opd.teacher"], default="cc_opd.student")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--eval-adapter", default=None, help="仅评测：adapter 目录；'base' 表示不加载 adapter")
    ap.add_argument("--eval-label", default="model")
    ap.add_argument("--no-shaping", action="store_true", help="消融：vanilla OPD")
    ap.add_argument("--lam", type=float, default=None)
    ap.add_argument("--c", type=float, default=None)
    ap.add_argument("--rho", type=float, default=None)
    ap.add_argument("--rollout-batch", type=int, default=None, help="覆盖 train.cc_opd.rollout_batch（缩减探针：32 prompts × 8 = 256 轨迹/step）")
    ap.add_argument("--skip-teacher", action="store_true", help="self-distillation：teacher 直接用冻结的 student 初始权重")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    set_seed(a.seed)
    cfg = load_device_config(a.device_config)
    from cmdpo.data import set_chat_kwargs
    set_chat_kwargs(cfg)
    processed = Path(a.data)
    processed.mkdir(parents=True, exist_ok=True)
    if a.stage in ("prepare", "all"):
        preflight(cfg, "ccopd_prepare", require_gpu=False)
        rows = load_hir(RAW)
        with open(processed / "hir.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        stats = hir_stats(rows)
        stats["split"] = write_split(rows, processed)  # 物化 train/eval 切分：训练侧按 id 排除 held-out（防泄漏）
        (processed / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(stats, ensure_ascii=False))
    data = str(processed / "hir.jsonl")
    if a.stage in ("teacher", "all") and not a.skip_teacher:
        preflight(cfg, "ccopd_teacher")
        bind_run(Path(a.run_root) / "teacher", {"protocol": "table_teacher_v4", "config": cfg.raw, "seed": a.seed,
                                               "data": fingerprint_files([Path(data), processed / "eval_ids.json"])})
        from ccopd.grpo import run_grpo_teacher
        print(json.dumps(run_grpo_teacher(cfg, data_path=data, run_dir=f"{a.run_root}/teacher", steps=a.steps, seed=a.seed)))
    if a.stage in ("distill", "all"):
        if a.no_shaping and a.skip_teacher:
            raise SystemExit("vanilla OPD 需要与 student 不同的 teacher：去掉 --skip-teacher，或用 --with-teacher 先训练 teacher")
        preflight(cfg, "ccopd_distill")
        from ccopd.ppo import run_cc_opd
        teacher_path = Path(f"{a.run_root}/teacher/adapter")
        if not a.skip_teacher and not teacher_path.exists():
            raise SystemExit(f"未指定 --skip-teacher 但找不到 teacher adapter: {teacher_path}；请先跑 --stage teacher 或显式加 --skip-teacher")
        teacher_adapter = str(teacher_path) if not a.skip_teacher else None
        kw = {k: v for k, v in {"lam": a.lam, "c": a.c, "rho": a.rho, "rollout_batch": a.rollout_batch}.items() if v is not None}
        label = "opd" if a.no_shaping else "cc_opd"
        bind_run(Path(a.run_root) / f"distill_{label}", {"protocol": "table_teacher_v4", "config": cfg.raw, "seed": a.seed,
                  "data": fingerprint_files([Path(data), processed / "eval_ids.json"]), "options": kw,
                  "shaping": not a.no_shaping, "self_teacher": a.skip_teacher,
                  "teacher": fingerprint_files(sorted(teacher_path.glob("*"))) if teacher_adapter else None})
        print(json.dumps(run_cc_opd(cfg, data_path=data, teacher_adapter=teacher_adapter, run_dir=f"{a.run_root}/distill_{label}",
                                    steps=a.steps, shaping=not a.no_shaping, label=label, seed=a.seed, **kw)))
    if a.stage in ("eval", "all"):
        preflight(cfg, "ccopd_eval")
        from common.modeling import load_causal_lm, load_peft
        from ccopd.evaluate import evaluate_ifeval, heldout_rows
        rows = heldout_rows(data)
        if a.eval_adapter == "base":
            arms = [("base", None)]
        elif a.eval_adapter:
            arms = [(a.eval_label, a.eval_adapter)]
        else:
            arms = [("base", None), ("cc_opd", f"{a.run_root}/distill_cc_opd")]
        for name, adapter in arms:
            model, tok = (load_peft(cfg, a.eval_model_key, adapter, trainable=False) if adapter
                          else load_causal_lm(cfg, a.eval_model_key))
            res = evaluate_ifeval(cfg, model, tok, rows)
            summary = {k: v for k, v in res.items() if k != "rows"}
            print(json.dumps({"arm": name, **summary}, ensure_ascii=False))
            out = Path(a.run_root) / f"eval_{name}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"arm": name, **res}, ensure_ascii=False, indent=1), encoding="utf-8")
            del model
    return 0


if __name__ == "__main__":
    sys.exit(main())
