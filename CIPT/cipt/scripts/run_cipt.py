#!/usr/bin/env python
"""CIPT 入口：合成配对 → compiler LoRA → planner SFT → CIPT（三组件可独立消融）→ held-out 翻转评测。

  python cipt/scripts/run_cipt.py --device-config hardware/rtx4060/device.yaml --stage prepare|compiler|sft|cipt|eval|all
      [--no-pair] [--no-flip] [--no-inv] [--constraints gold|predicted] [--steps N] [--label NAME]
"""
import argparse
import json
import sys
from pathlib import Path

import _bootstrap  # noqa: F401
from ciptlib import pairs
from ciptlib.compiler import compiler_metrics, predict, retained_pairs, run_compiler
from ciptlib.train import evaluate_planner, run_cipt, run_planner_sft
from cmdpo.data import read_jsonl, write_jsonl
from common.device_config import load_device_config
from common.modeling import load_peft
from common.preflight import preflight
from common.runtime import set_seed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--stage", choices=["prepare", "compiler", "sft", "cipt", "eval", "all"], default="all")
    ap.add_argument("--run-root", default="runs/cipt")
    ap.add_argument("--data", default="data/processed/cipt")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--n", type=int, default=None)
    ap.add_argument("--no-pair", action="store_true")
    ap.add_argument("--no-flip", action="store_true")
    ap.add_argument("--no-inv", action="store_true")
    ap.add_argument("--constraints", choices=["gold", "predicted"], default="gold")
    ap.add_argument("--strict", action="store_true",
                    help="评测 predicted 约束时不回退 gold：compiler 未预测出的样本计入 n_fallback 而非冒充 gold 结果")
    ap.add_argument("--beta", type=float, default=None, help="Eq.5 的 β（缺省 DEFAULTS=1.0；λ 敏感性实验用）")
    ap.add_argument("--mu", type=float, default=None, help="Eq.6 的 µ（缺省 1.0）")
    ap.add_argument("--lam-flip", type=float, default=None, help="Eq.7 的 λ_f（缺省 1.0）")
    ap.add_argument("--lam-inv", type=float, default=None, help="Eq.7 的 λ_i（缺省 1.0）")
    ap.add_argument("--label", default="cipt")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    set_seed(a.seed)
    cfg = load_device_config(a.device_config)
    from cmdpo.data import set_chat_kwargs
    set_chat_kwargs(cfg)
    Path(a.data).mkdir(parents=True, exist_ok=True)
    run_root = Path(a.run_root)
    if a.stage in ("prepare", "all"):
        preflight(cfg, "cipt_prepare", require_gpu=False)
        n = a.n or int(cfg.get("demo.examples", default=1500))
        out = pairs.synthesize(n, seed=a.seed)
        write_jsonl(f"{a.data}/pairs.jsonl", out["pairs"])
        write_jsonl(f"{a.data}/stats.json", [out["stats"]])
        print(json.dumps(out["stats"], ensure_ascii=False))
    records = read_jsonl(f"{a.data}/pairs.jsonl") if Path(f"{a.data}/pairs.jsonl").exists() else []
    split = max(1, len(records) // 5)
    train, held = records[split:], records[:split]
    if a.stage in ("compiler", "all"):
        preflight(cfg, "cipt_compiler")
        print(json.dumps(run_compiler(cfg, records=train, run_dir=str(run_root / "compiler"), steps=a.steps, seed=a.seed)))
    if a.stage in ("sft", "all"):
        preflight(cfg, "cipt_sft")
        print(json.dumps(run_planner_sft(cfg, records=train, run_dir=str(run_root / "planner_sft"), steps=a.steps, seed=a.seed)))
    if a.stage in ("cipt", "eval", "all"):
        preflight(cfg, "cipt_train")
        preds_cache = run_root / "preds.json"
        if a.stage == "eval" and preds_cache.exists():
            preds = json.loads(preds_cache.read_text(encoding="utf-8"))  # 复用 cipt 阶段缓存的 compiler 预测
        else:
            model, tok = load_peft(cfg, "cipt.compiler", run_root / "compiler" / "adapter", trainable=False)
            model.to(cfg.resolve_device())
            preds = predict(cfg, model, tok, records)
            del model
            preds_cache.parent.mkdir(parents=True, exist_ok=True)
            preds_cache.write_text(json.dumps(preds, ensure_ascii=False), encoding="utf-8")
        for r in records:
            r["pred"] = preds.get(r["id"], {})
        # compiler 指标只在 held-out 上算（train 上的预测仅用于 retained_pairs 过滤）
        metrics = compiler_metrics(held, preds)
        write_jsonl(f"{a.data}/compiler_metrics.json", [metrics])
        print("compiler:", json.dumps(metrics))
        kept, drop_stats = retained_pairs(train, preds) if a.constraints == "predicted" else (train, {"total": len(train), "compiler_mismatch": 0, "discard_rate": 0.0})
        write_jsonl(f"{a.data}/retention.json", [drop_stats])
        print("retention:", json.dumps(drop_stats))
        if a.stage in ("cipt", "all"):
            print(json.dumps(run_cipt(cfg, records=kept, sft_dir=str(run_root / "planner_sft"), run_dir=str(run_root / a.label),
                                      steps=a.steps, use_pair=not a.no_pair, use_flip=not a.no_flip, use_inv=not a.no_inv,
                                      constraints=a.constraints, label=a.label, beta=a.beta, mu=a.mu,
                                      lam_flip=a.lam_flip, lam_inv=a.lam_inv, seed=a.seed)))
    if a.stage in ("eval", "all"):
        # 主实验评测 planner_sft 与 a.label；消融（label != cipt）只评测自身
        eval_arms = ["planner_sft", a.label] if a.label == "cipt" else [a.label]
        cons_list = ["gold"] if a.constraints == "gold" else ["gold", a.constraints]
        eval_dir = run_root / "eval"
        eval_dir.mkdir(parents=True, exist_ok=True)
        for name in eval_arms:
            model, tok = load_peft(cfg, "cipt.planner", run_root / name / "adapter", trainable=False)
            model.to(cfg.resolve_device())
            for c in cons_list:
                m = evaluate_planner(cfg, model, tok, held, constraints=c, strict=a.strict)
                rec = {"arm": name, "constraints": c, "strict": a.strict, **m}
                (eval_dir / f"{name}_{c}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
                print(json.dumps({k: v for k, v in rec.items() if k != "rows"}, ensure_ascii=False))
            del model
    return 0


if __name__ == "__main__":
    sys.exit(main())
