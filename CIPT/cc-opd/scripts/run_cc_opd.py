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
PROCESSED = ROOT / "data" / "processed" / "ccopd" / "table_teacher_v5"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--stage", choices=["prepare", "teacher", "distill", "eval", "all"], default="all")
    ap.add_argument("--run-root", default="runs/ccopd/table_teacher_v5")
    ap.add_argument("--data", default=str(PROCESSED), help="固化的 HIR train/eval 切分目录")
    ap.add_argument("--eval-model-key", choices=["cc_opd.student", "cc_opd.teacher"], default="cc_opd.student")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--eval-adapter", default=None, help="仅评测：adapter 目录；'base' 表示不加载 adapter")
    ap.add_argument("--eval-limit", type=int)
    ap.add_argument("--eval-tokens", type=int)
    ap.add_argument("--eval-label", default="model")
    ap.add_argument("--full-hir", action="store_true", help="Prepare all HIR for external evaluation only")
    ap.add_argument("--teacher-reward", choices=("ir", "cr"), default="ir")
    ap.add_argument("--topk-loss", choices=("rkl", "srkl"))
    ap.add_argument("--no-shaping", action="store_true", help="消融：vanilla OPD")
    ap.add_argument("--lam", type=float, default=None)
    ap.add_argument("--c", type=float, default=None)
    ap.add_argument("--rho", type=float, default=None)
    ap.add_argument("--short-probe", action="store_true", help="Limit A800 smoke to 4 prompts and 128 response tokens")
    ap.add_argument("--rollout-batch", type=int, default=None, help="覆盖 train.cc_opd.rollout_batch（缩减探针：32 prompts × 8 = 256 轨迹/step）")
    ap.add_argument("--skip-teacher", action="store_true", help="self-distillation：teacher 直接用冻结的 student 初始权重")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--distill-teacher", choices=("ir","cr"), default="ir", help="Explicit teacher for distill only")
    a = ap.parse_args()
    if a.distill_teacher == "cr" and (a.stage != "distill" or a.skip_teacher):
        ap.error("--distill-teacher cr requires an independent --stage distill")
    if a.full_hir and a.stage != "prepare":
        ap.error("--full-hir applies to prepare only")
    if a.teacher_reward == "cr" and (a.stage != "teacher" or a.skip_teacher):
        ap.error("GRPO-CR is a standalone --stage teacher control")
    if a.topk_loss and (a.stage not in ("distill", "all") or a.no_shaping or a.skip_teacher or
                        any(x is not None for x in (a.lam, a.c, a.rho))):
        ap.error("Teacher-TopK requires independent teacher, without PPO options")
    teacher_label = "teacher" if a.teacher_reward == "ir" else "grpo_cr"
    label = ("topk_" + a.topk_loss if a.topk_loss else "opd" if a.no_shaping else
             "self_cc_opd" if a.skip_teacher else "cc_opd")
    if a.distill_teacher == "cr":
        label += "_from_cr"
    shaping = not (a.no_shaping or a.topk_loss)
    set_seed(a.seed)
    cfg = load_device_config(a.device_config)
    if a.short_probe:
        if not a.steps or not 0 < a.steps <= 8 or a.rollout_batch is not None:
            ap.error("--short-probe requires 1-8 steps and no other batch override")
        cfg.raw["train"]["cc_opd"].update(teacher_batch=4, teacher_response_len=128,
                                          rollout_batch=4, max_response_len=128)
    from cmdpo.data import set_chat_kwargs
    set_chat_kwargs(cfg)
    processed = Path(a.data)
    processed.mkdir(parents=True, exist_ok=True)
    if a.stage in ("prepare", "all"):
        preflight(cfg, "ccopd_prepare", require_gpu=False)
        rows = load_hir(RAW)
        previous = processed / "eval_ids.json"
        if previous.exists() and bool(json.loads(previous.read_text(encoding="utf-8"))) == a.full_hir:
            raise ValueError("Choose a separate directory when changing the HIR split")
        if a.full_hir and len(rows) != 16968:
            raise ValueError("Expected the complete HIR-16K release")
        with open(processed / "hir.jsonl", "w", encoding="utf-8", newline="\n") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        stats = hir_stats(rows)
        stats["split"] = write_split(rows, processed, full_hir=a.full_hir)  # 物化 train/eval 切分：训练侧按 id 排除 held-out（防泄漏）
        (processed / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(stats, ensure_ascii=False))
    data = str(processed / "hir.jsonl")
    protocol = "table_teacher_v5" if json.loads((processed / "eval_ids.json").read_text(encoding="utf8")) else "full_hir_v9"
    if cfg.get("budget.hir_quotas", default=None):
        protocol = "budget_hir_v1"
    if a.stage in ("teacher", "all") and not a.skip_teacher:
        import os
        if cfg.requires_gpu and not os.environ.get("CC_QWEN_BASE_URL"):
            from common.tongyi_judge import load_keys
            load_keys("deepseek")
        judge = os.environ.get("DEEPSEEK_JUDGE_MODEL", "deepseek-v4-pro") if os.environ.get("DEEPSEEK_API_KEY") else "rules_only"
        if os.environ.get("CC_QWEN_BASE_URL"):
            judge = {"model": os.environ.get("CC_QWEN_MODEL", "qwen2.5-14b-awq"), "endpoint": os.environ["CC_QWEN_BASE_URL"]}
        preflight(cfg, "ccopd_teacher")
        bind_run(Path(a.run_root) / teacher_label, {"judge": judge, "protocol": protocol, "config": cfg.raw, "seed": a.seed,
                                               "data": fingerprint_files([Path(data), processed / "train.jsonl", processed / "eval_ids.json"])})
        from ccopd.grpo import run_grpo_teacher
        print(json.dumps(run_grpo_teacher(cfg, data_path=data, run_dir=f"{a.run_root}/{teacher_label}", reward_mode=a.teacher_reward, steps=a.steps, seed=a.seed)))
    if a.stage in ("distill", "all"):
        if a.no_shaping and a.skip_teacher:
            raise SystemExit("vanilla OPD 需要与 student 不同的 teacher：去掉 --skip-teacher，或用 --with-teacher 先训练 teacher")
        preflight(cfg, "ccopd_distill")
        from ccopd.ppo import run_cc_opd
        teacher_path = Path(a.run_root) / ("grpo_cr" if a.distill_teacher == "cr" else "teacher") / "adapter"
        if not a.skip_teacher and not teacher_path.exists():
            raise SystemExit(f"未指定 --skip-teacher 但找不到 teacher adapter: {teacher_path}；请先跑 --stage teacher 或显式加 --skip-teacher")
        teacher_adapter = str(teacher_path) if not a.skip_teacher else None
        kw = {k: v for k, v in {"lam": a.lam, "c": a.c, "rho": a.rho, "rollout_batch": a.rollout_batch}.items() if v is not None}
        if a.topk_loss:
            kw["direct"] = a.topk_loss
        bind_run(Path(a.run_root) / f"distill_{label}", {"protocol": protocol, "config": cfg.raw, "seed": a.seed,
                  "data": fingerprint_files([Path(data), processed / "train.jsonl", processed / "eval_ids.json"]), "options": kw,
                  "shaping": shaping, "self_teacher": a.skip_teacher,
                  "teacher": fingerprint_files(sorted(teacher_path.glob("*"))) if teacher_adapter else None})
        print(json.dumps(run_cc_opd(cfg, data_path=data, teacher_adapter=teacher_adapter, run_dir=f"{a.run_root}/distill_{label}",
                                    steps=a.steps, shaping=shaping, label=label, seed=a.seed, **kw)))
    if a.stage in ("eval", "all"):
        preflight(cfg, "ccopd_eval")
        from common.modeling import load_causal_lm, load_peft
        from ccopd.evaluate import evaluate_ifeval, heldout_rows
        rows = heldout_rows(data)[:a.eval_limit]
        if not rows:
            raise ValueError("No HIR holdout. Use external benchmarks for full-HIR training.")
        if a.eval_adapter == "base":
            arms = [("base", None)]
        elif a.eval_adapter:
            arms = [(a.eval_label, a.eval_adapter)]
        else:
            arms = [("base", None), (label, f"{a.run_root}/distill_{label}")]
        for name, adapter in arms:
            model, tok = (load_peft(cfg, a.eval_model_key, adapter, trainable=False) if adapter
                          else load_causal_lm(cfg, a.eval_model_key))
            res = evaluate_ifeval(cfg, model, tok, rows, max_tokens=a.eval_tokens)
            summary = {k: v for k, v in res.items() if k != "rows"}
            print(json.dumps({"arm": name, **summary}, ensure_ascii=False))
            out = Path(a.run_root) / f"eval_{name}.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"arm": name, **res}, ensure_ascii=False, indent=1), encoding="utf-8")
            del model
    return 0


if __name__ == "__main__":
    sys.exit(main())
