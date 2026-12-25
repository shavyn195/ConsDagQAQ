#!/usr/bin/env python
"""CM-DPO 训练与评测入口（一条命令完成 SFT → DPO → 评测，便于 demo / smoke / 正式实验复用）。

  python cmd-dpo/scripts/run_cm_dpo.py --device-config hardware/rtx4060/device.yaml --stage sft|dpo|eval|all
      --data data/processed/cmdpo --run-root runs/cmdpo   [--steps N] [--sft-dir DIR] [--dpo-dir DIR]
      [--no-margin] [--no-soft] [--label NAME]
"""
import argparse
import json
import sys
from pathlib import Path

import _bootstrap  # noqa: F401
from cmdpo import data as D
from cmdpo.data import set_chat_kwargs
from cmdpo.evaluate import evaluate
from cmdpo.train import run_dpo, run_sft
from common.device_config import load_device_config
from common.logging_utils import RunLogger
from common.modeling import load_causal_lm, load_peft
from common.preflight import preflight
from common.provenance import bind_run, fingerprint_files
from common.runtime import set_seed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--stage", choices=["sft", "dpo", "eval", "all"], default="all")
    ap.add_argument("--data", default="data/processed/cmdpo/dual_domain_v11")
    ap.add_argument("--run-root", default="runs/cmdpo/dual_domain_v11")
    ap.add_argument("--sft-dir", default=None)
    ap.add_argument("--dpo-dir", default=None)
    ap.add_argument("--sft-lr", type=float, help="Override SFT rate for the tiny demo")
    ap.add_argument("--steps", type=int, default=None, help="覆盖训练步数（demo 用）")
    ap.add_argument("--no-margin", action="store_true", help="消融：去掉 severity margin（退化为 DPO）")
    ap.add_argument("--no-soft", action="store_true", help="消融：去掉软约束项")
    ap.add_argument("--label", default="cm_dpo")
    ap.add_argument("--severity-mode", choices=["raw", "normalized"], default="normalized",
                    help="ΔV 尺度：normalized=Table 11 主配置（默认）；raw=原始尺度消融")
    ap.add_argument("--eval-adapter", default=None, help="仅评测：adapter 目录；'base' 表示不加载 adapter")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    set_seed(a.seed)
    cfg = load_device_config(a.device_config)
    set_chat_kwargs(cfg)
    steps = a.steps or int(cfg.get("demo.steps", default=0)) or None
    sft_dir = a.sft_dir or f"{a.run_root}/sft"
    dpo_dir = a.dpo_dir or f"{a.run_root}/{a.label}"
    manifest = Path(a.data) / "manifest.json"
    info = json.loads(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
    if info and info.get("verifier") != "paper_order_v10" and a.stage in ("sft","dpo","all"):
        raise RuntimeError("Pre-v10 travel labels require regeneration or re-verification under App.12.2")
    if info.get("protocol") == "rtmed_v1" and not info.get("target_reached"):
        raise RuntimeError("RT-MED dataset incomplete")
    protocol = info.get("generation", info.get("protocol", "custom")) + "_exact_epochs_token_v11"
    if a.stage in ("sft", "all"):
        preflight(cfg, "cmdpo_sft")
        bind_run(sft_dir, {"protocol": protocol, "config": cfg.raw, "seed": a.seed,
                           **({"sft_lr": a.sft_lr} if a.sft_lr else {}), "data": fingerprint_files([Path(a.data) / "sft.jsonl"])})
        print(json.dumps(run_sft(cfg, lr=a.sft_lr, data_path=f"{a.data}/sft.jsonl", run_dir=sft_dir, steps=steps,
                                trace=bool(cfg.get("train.cmd_dpo_sft.trace", default=True)), seed=a.seed)))
    if a.stage in ("dpo", "all"):
        preflight(cfg, "cmdpo_dpo")
        bind_run(dpo_dir, {"protocol": protocol, "config": cfg.raw, "seed": a.seed,
                           "data": fingerprint_files([Path(a.data) / "pairs.jsonl"]),
                           "sft": fingerprint_files(sorted((Path(sft_dir) / "adapter").glob("*"))),
                           "severity": a.severity_mode, "margin": not a.no_margin, "soft": not a.no_soft})
        print(json.dumps(run_dpo(cfg, data_path=f"{a.data}/pairs.jsonl", sft_dir=sft_dir, run_dir=dpo_dir, steps=steps,
                                use_margin=not a.no_margin, use_soft=not a.no_soft, label=a.label, seed=a.seed,
                                severity_mode=a.severity_mode)))
    if a.stage in ("eval", "all"):
        preflight(cfg, "cmdpo_eval")
        Path(dpo_dir).mkdir(parents=True, exist_ok=True)
        evals = D.read_jsonl(f"{a.data}/eval.jsonl")
        arms = [("base", None), ("sft", sft_dir), (a.label, dpo_dir)]
        if a.eval_adapter:  # 只评一个 arm
            arms = [(Path(a.eval_adapter).name, None if a.eval_adapter == "base" else a.eval_adapter)]
        for name, adapter in arms:
            use_vllm = cfg.get("inference.engine") == "vllm" and cfg.get("inference.vllm.enabled", default=False)
            if use_vllm:
                # The isolated process owns generation. Avoid a second 4B model in GPU memory.
                model, tok = None, None
            elif adapter is None:
                model, tok = load_causal_lm(cfg, "cmd_dpo.backbone")
            else:
                model, tok = load_peft(cfg, "cmd_dpo.backbone", adapter, trainable=False)
            if model is not None:
                model.to(cfg.resolve_device()).eval()
            m = evaluate(cfg, model, tok, evals, adapter=adapter)
            print(json.dumps({"arm": name, "n": m["n"], "pr": m["pr"], "dr": m["dr"], "soft_mean": m["soft_mean"],
                              "violations": m["violations"]}, ensure_ascii=False))
            with open(f"{dpo_dir}/eval_{name}.json", "w", encoding="utf-8") as f:
                json.dump({"metrics": {k: v for k, v in m.items() if k != "rows"}, "rows": m["rows"]}, f, ensure_ascii=False, indent=1)
            del model


if __name__ == "__main__":
    sys.exit(main())
