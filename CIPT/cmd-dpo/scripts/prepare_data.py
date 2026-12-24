#!/usr/bin/env python
"""CM-DPO 数据合成：DCCG 实例 → SFT 轨迹 + 验证过的偏好对 + held-out 评测集。

用法：python cmd-dpo/scripts/prepare_data.py --device-config hardware/rtx4060/device.yaml --n 200
"""
import argparse
import json
from pathlib import Path
import hashlib

import _bootstrap  # noqa: F401
from cmdpo import data as D
from cmdpo.synthesis import synthesize, synthesize_mixed
from common.device_config import load_device_config
from common.preflight import preflight
from common.runtime import set_seed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--n", type=int, default=None, help="旧协议：原始实例数")
    ap.add_argument("--target-pairs", type=int, default=None,
                    help="新协议：verified preference pair 数；与 --n 互斥")
    ap.add_argument("--target-eval", type=int, default=None,
                    help="target-pairs 模式的独立 held-out 评测实例数（默认 pair 数的 1/4）")
    ap.add_argument("--max-instances", type=int, default=None,
                    help="target-pairs 模式的安全上限，默认目标数的 3 倍")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--domains", choices=["travel", "retail", "mixed"], default="travel",
                    help="mixed: Table 2 travel:retail=8400:6600; requires --target-pairs")
    ap.add_argument("--out", default="data/processed/cmdpo/dual_domain_v10")
    ap.add_argument("--world", default=None, help="JSON，覆盖世界规模参数（demo 用小世界）")
    ap.add_argument("--retail-world", default="{}", help="JSON retail world overrides; formal default: 7 products/category")
    a = ap.parse_args()
    set_seed(a.seed)
    cfg = load_device_config(a.device_config)
    preflight(cfg, "cmdpo_prepare", require_gpu=False)
    if a.n is not None and a.target_pairs is not None:
        ap.error("--n and --target-pairs are mutually exclusive")
    n = a.n if a.n is not None else (None if a.target_pairs is not None else int(cfg.get("demo.examples", default=15000)))
    world = json.loads(a.world) if a.world else cfg.get("demo.world", default=None)
    if world:  # YAML/JSON 都接受
        world = json.loads(world) if isinstance(world, str) else world
    if a.domains == "mixed":
        if a.target_pairs is None:
            ap.error("--domains mixed requires --target-pairs (verified pair count)")
        out = synthesize_mixed(seed=a.seed, world_kwargs=world, target_pairs=a.target_pairs,
                               target_eval=a.target_eval if a.target_eval is not None else max(2, a.target_pairs // 4),
                               max_instances=a.max_instances, retail_world_kwargs=json.loads(a.retail_world))
    else:
        out = synthesize(n, seed=a.seed, world_kwargs=world, target_pairs=a.target_pairs,
                         target_eval=a.target_eval, max_instances=a.max_instances, domain=a.domains)
    D.write_jsonl(f"{a.out}/sft.jsonl", out["sft"])
    D.write_jsonl(f"{a.out}/pairs.jsonl", out["pairs"])
    D.write_jsonl(f"{a.out}/eval.jsonl", out["eval"])
    D.write_jsonl(f"{a.out}/stats.json", [out["stats"]])
    files = [Path(a.out) / f"{name}.jsonl" for name in ("sft", "pairs", "eval")]
    manifest = {"verifier":"paper_order_v10", "protocol": "dual_domain_v10" if a.domains == "mixed" else "single_domain",
                "domains": a.domains, "seed": a.seed, "travel_world_kwargs": world or {},
                "retail_world_kwargs": json.loads(a.retail_world),
                "target_pairs": a.target_pairs, "target_eval": a.target_eval,
                "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    (Path(a.out) / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out["stats"], ensure_ascii=False))
    print(f"sft={len(out['sft'])} pairs={len(out['pairs'])} eval={len(out['eval'])} -> {a.out}")


if __name__ == "__main__":
    main()
