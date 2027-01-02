#!/usr/bin/env python
"""CIPT: compiler → canonical edit SFT → pair/flip → preference and verified generation.

  python cipt/scripts/run_cipt.py --device-config hardware/rtx4060/device.yaml --stage prepare|compiler|sft|cipt|eval|all
      [--no-pair] [--no-flip] [--no-inv] [--constraints gold|predicted] [--steps N] [--label NAME]
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import _bootstrap  # noqa: F401
from ciptlib import pairs
from ciptlib.compiler import compiler_metrics, predict, retained_pairs, run_compiler
from ciptlib.train import evaluate_planner, run_cipt, run_planner_sft
from ciptlib.inference import evaluate_generated, evaluate_symbolic
from cmdpo.data import read_jsonl, write_jsonl
from common.device_config import load_device_config
from common.modeling import load_peft
from common.preflight import preflight
from common.provenance import fingerprint_files, bind_run
from common.runtime import set_seed


def atomic_json(path, value):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


def certify_once(folder, inputs, compute):
    """Reuse an offline check only when the content, settings and report still match."""
    from ciptlib.quality import signature
    path = folder / "report.json"
    if (folder / "experiment.identity.json").exists():
        report = json.loads(path.read_bytes())
    else:
        report = compute()
        folder.mkdir(exist_ok=True, parents=True)
        atomic_json(path, report)
    bind_run(folder, {"inputs": inputs, "report_sha256": signature(report)})
    return report


def source_gate(cfg, root, path, records):
    from cipt.scripts.audit_data import audit
    from ciptlib.quality import signature
    from common.preflight import code_hash
    tok = cfg.model_path("cipt.planner")
    inputs = dict(code=code_hash(), data=fingerprint_files([path]), config=cfg.raw,
                  tokenizer=fingerprint_files(sorted(Path(tok).glob("*.json"))))
    if len(records) != cfg.get("budget.cipt_worlds") or signature(records) != signature(read_jsonl(path)):
        raise ValueError("Unexpected CIPT size or data changed during read")
    report = certify_once(root / "quality/source", inputs, lambda: audit(path, tok, cfg=cfg))
    if report["sha256"] != inputs["data"][0]["sha256"]:
        raise ValueError("CIPT source changed during audit")


def predict_shards(cfg, model, tok, records, run_root, cache_id, size=128):
    """Resume a large compiler pass at a deterministic batch boundary."""
    key = hashlib.sha256(json.dumps(cache_id, sort_keys=True).encode()).hexdigest()
    folder = run_root / "compiler_shards" / key
    folder.mkdir(parents=True, exist_ok=True)
    preds = {}
    for i in range(0, len(records), size):
        chunk = records[i:i+size]
        path = folder / f"{i:08d}.json"
        cached = path.is_file()
        part = json.loads(path.read_text(encoding="utf8")) if cached else predict(cfg, model, tok, chunk)
        if set(part) != {r["id"] for r in chunk} or set(part).intersection(preds):
            raise ValueError(f"Unexpected compiler prediction IDs: {path}")
        if not cached:
            atomic_json(path, part)
        preds.update(part)
        print(f"Compiled {len(preds)}/{len(records)} pairs", flush=True)
    return preds


def planner_data(cfg, run_root, data_path, records, train, held, constraints):
    """Compile before either planner stage; reuse only a content-matched cache."""
    if constraints == "gold":
        return train, None
    adapter = run_root / "compiler" / "adapter"
    if not (adapter / "adapter_config.json").exists():
        raise ValueError("Predicted planner SFT requires a trained compiler; run --stage compiler first")
    cache_id = fingerprint_files([Path(data_path), *sorted(adapter.glob("*"))])
    preds_cache, cache_meta = run_root / "preds.json", run_root / "preds.identity.json"
    if preds_cache.exists() and cache_meta.exists() and json.loads(cache_meta.read_text(encoding="utf-8")) == cache_id:
        preds = json.loads(preds_cache.read_text(encoding="utf-8"))
    else:
        model, tok = load_peft(cfg, "cipt.compiler", adapter, trainable=False)
        model.to(cfg.resolve_device())
        preds = predict_shards(cfg, model, tok, records, run_root, cache_id)
        del model
        cache_meta.unlink(missing_ok=True)
        atomic_json(preds_cache, preds)
        atomic_json(cache_meta, cache_id)
    if len(preds) != len(records) or set(preds) != {r["id"] for r in records}:
        raise ValueError("Incomplete compiler cache")
    budgeted = cfg.get("budget.cipt_worlds", default=None) is not None
    if budgeted:
        from ciptlib.quality import verify_annotations, certify_sequences
        from common.modeling import load_tokenizer
        annotations = verify_annotations(records, preds)
    for r in records:
        r["pred"] = preds.get(r["id"], {})
    metrics = compiler_metrics(held, preds)
    print("compiler:", json.dumps(metrics))
    kept, drop_stats = retained_pairs(train, preds)
    if budgeted:
        inputs = dict(compiler=cache_id, annotations=annotations, retained_ids=[r["id"] for r in kept],
                      retention=drop_stats, metrics=metrics)
        certify_once(run_root / "quality/planner", inputs, lambda: certify_sequences(
            kept, load_tokenizer(cfg.model_path("cipt.planner")), cfg, "predicted"))
    write_jsonl(run_root / "compiler_metrics.json", [metrics])
    write_jsonl(run_root / "retention.json", [drop_stats])
    print("retention:", json.dumps(drop_stats))
    return kept, cache_id


def bind_planner_sft(run_root, constraints, compiler_id, kept, sft_lr=None):
    """Reject legacy gold warmup and changed retained sets, including stage=cipt."""
    bind_run(run_root / "planner_sft", {"protocol": "compiled_sft_v12", "constraints": constraints,
             **({"sft_lr": sft_lr} if sft_lr else {}), "compiler": compiler_id, "retained_ids": [r["id"] for r in kept], "planner_input": "canonical_only"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--stage", choices=["prepare", "compiler", "sft", "cipt", "eval", "all"], default="all")
    ap.add_argument("--run-root", default="runs/cipt/compiled_sft_v12")
    ap.add_argument("--data", default="data/processed/cipt/bounded_edits_v12")
    ap.add_argument("--sft-lr", type=float, help="Override planner SFT learning rate for the tiny demo")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--n", type=int, default=None)
    ap.add_argument("--no-pair", action="store_true")
    ap.add_argument("--no-flip", action="store_true")
    ap.add_argument("--no-inv", action="store_true", help="兼容旧命令；canonical-only 始终省略 invariance")
    ap.add_argument("--constraints", choices=["gold", "predicted"], default="predicted")
    ap.add_argument("--eval-candidates", type=int, default=1, help="生成评测的确定性 beam 候选数，默认 greedy=1")
    ap.add_argument("--strict", action="store_true",
                    help="兼容旧命令；predicted 现在始终不回退 gold")
    ap.add_argument("--beta", type=float, default=None, help="Eq.5 的 β（缺省 DEFAULTS=1.0；λ 敏感性实验用）")
    ap.add_argument("--mu", type=float, default=None, help="Eq.6 的 µ（缺省 1.0）")
    ap.add_argument("--lam-flip", type=float, default=None, help="Eq.7 的 λ_f（缺省 1.0）")
    ap.add_argument("--lam-inv", type=float, default=None, help="canonical-only 接口固定 λ_i=0；仅接受 0")
    ap.add_argument("--method", choices=["cipt", "dpo", "cm_dpo", "random_dpo", "self_cc_opd"], default="cipt")
    ap.add_argument("--preference-lr",type=float,help="Development override, bind it to the preference checkpoint")
    ap.add_argument("--lam-sft", type=float, default=0.1)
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
        n = a.n or int(cfg.get("demo.examples", default=15000))
        out = pairs.synthesize(n, seed=a.seed)
        write_jsonl(f"{a.data}/pairs.jsonl", out["pairs"])
        write_jsonl(f"{a.data}/stats.json", [out["stats"]])
        print(json.dumps(out["stats"], ensure_ascii=False))
    records = read_jsonl(f"{a.data}/pairs.jsonl") if Path(f"{a.data}/pairs.jsonl").exists() else []
    if not records or any(r.get("protocol") != pairs.PROTOCOL for r in records):
        raise SystemExit(f"需要 {pairs.PROTOCOL} 数据；先用新的 --data 目录执行 --stage prepare")
    if a.stage != "prepare":
        if cfg.get("budget.cipt_worlds", default=None) is not None:
            source_gate(cfg, run_root, Path(a.data) / "pairs.jsonl", records)
        bind_run(run_root, {"protocol": "compiled_sft_v12", "config": cfg.raw,
                            "data": fingerprint_files([Path(a.data) / "pairs.jsonl"]), "seed": a.seed})
    split = max(1, len(records) // 5)
    train, held = records[split:], records[:split]
    if a.stage in ("compiler", "all"):
        preflight(cfg, "cipt_compiler")
        print(json.dumps(run_compiler(cfg, records=train, run_dir=str(run_root / "compiler"), steps=a.steps, seed=a.seed)))
    if a.stage in ("sft", "cipt", "eval", "all"):
        preflight(cfg, "cipt_train")
        kept, cache_id = planner_data(cfg, run_root, Path(a.data) / "pairs.jsonl", records, train, held, a.constraints)
        if a.stage != "eval" and not kept:
            raise ValueError("No retained planner training pairs; inspect retention.json instead of using gold")
        if getattr(cfg, "requires_gpu", False) and (len(records) >= 15000 or cfg.get('budget.cipt_worlds', default=None) == len(records)) and a.stage != "eval":
            required = ({"recipient_swap","release_tighten"} if all(r.get("stress")=="release_v1" for r in records)
                        else set(pairs.INTERVENTIONS))
            absent = required - {r["kind"] for r in kept}
            if absent:
                raise RuntimeError(f"Lost all examples for {sorted(absent)}; inspect retention before training")
        bind_planner_sft(run_root, a.constraints, cache_id, kept, a.sft_lr)
        if a.stage in ("sft", "all"):
            print(json.dumps(run_planner_sft(cfg, records=kept, constraints=a.constraints, lr=a.sft_lr,
                              run_dir=str(run_root / "planner_sft"), steps=a.steps, seed=a.seed)))
        if a.stage in ("cipt", "all"):
            bind_run(run_root / a.label, {"method": a.method, **({"preference_lr":a.preference_lr} if a.preference_lr is not None else {}), "lam_sft": a.lam_sft, "constraints": a.constraints, "no_pair": a.no_pair, "no_flip": a.no_flip,
                                         "beta": a.beta, "mu": a.mu, "lam_flip": a.lam_flip,
                                         "compiler": cache_id if a.constraints == "predicted" else None,
                                         "sft": fingerprint_files(sorted((run_root / "planner_sft" / "adapter").glob("*"))),
                                         "planner_input": "canonical_only", "invariance": False})
            print(json.dumps(run_cipt(cfg, records=kept, sft_dir=str(run_root / "planner_sft"), run_dir=str(run_root / a.label),
                                      steps=a.steps, use_pair=not a.no_pair, use_flip=not a.no_flip, use_inv=not a.no_inv,
                                      constraints=a.constraints, label=a.label, beta=a.beta, mu=a.mu,
                                      lam_flip=a.lam_flip, lam_inv=a.lam_inv, seed=a.seed, lam_sft=a.lam_sft, method=a.method, preference_lr=a.preference_lr)))
    if a.stage in ("eval", "all"):
        # 主实验评测 planner_sft 与 a.label；消融（label != cipt）只评测自身
        eval_arms = ["planner_sft", a.label] if a.label == "cipt" else [a.label]
        cons_list = ["gold"] if a.constraints == "gold" else ["gold", a.constraints]
        eval_dir = run_root / "eval"
        eval_dir.mkdir(parents=True, exist_ok=True)
        if a.label == "cipt":
            for view in cons_list:
                check = evaluate_symbolic(held, view)
                (eval_dir / f"symbolic_{view}.json").write_text(json.dumps(check, indent=1), encoding="utf-8")
        for name in eval_arms:
            model, tok = load_peft(cfg, "cipt.planner", run_root / name / "adapter", trainable=False)
            model.to(cfg.resolve_device())
            for c in cons_list:
                m = evaluate_planner(cfg, model, tok, held, constraints=c, strict=a.strict)
                rec = {"arm": name, "constraints": c, "strict": a.strict, **m}
                (eval_dir / f"{name}_{c}.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
                print(json.dumps({k: v for k, v in rec.items() if k != "rows"}, ensure_ascii=False))
                generated = evaluate_generated(cfg, model, tok, held, constraints=c, candidates=a.eval_candidates)
                (eval_dir / f"{name}_{c}_generated.json").write_text(json.dumps(generated, ensure_ascii=False, indent=1), encoding="utf-8")
                print(json.dumps({"arm": name, **{k: v for k, v in generated.items() if k != "rows"}}, ensure_ascii=False))
            del model
    return 0


if __name__ == "__main__":
    sys.exit(main())
