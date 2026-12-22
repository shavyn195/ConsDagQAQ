#!/usr/bin/env python
"""CM-DPO 数据合成：DCCG 实例 → SFT 轨迹 + 验证过的偏好对 + held-out 评测集。

用法：python cmd-dpo/scripts/prepare_data.py --device-config hardware/rtx4060/device.yaml --n 200
"""
import argparse
import json

import _bootstrap  # noqa: F401
from cmdpo import data as D
from cmdpo.synthesis import synthesize
from common.device_config import load_device_config
from common.preflight import preflight
from common.runtime import set_seed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--n", type=int, default=None, help="实例数（默认取配置 demo.examples 或 15000）")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="data/processed/cmdpo/paper_alignment_v2")
    ap.add_argument("--world", default=None, help="JSON，覆盖世界规模参数（demo 用小世界）")
    a = ap.parse_args()
    set_seed(a.seed)
    cfg = load_device_config(a.device_config)
    preflight(cfg, "cmdpo_prepare", require_gpu=False)
    n = a.n or int(cfg.get("demo.examples", default=15000))
    world = json.loads(a.world) if a.world else cfg.get("demo.world", default=None)
    if world:  # YAML/JSON 都接受
        world = json.loads(world) if isinstance(world, str) else world
    out = synthesize(n, seed=a.seed, world_kwargs=world)
    D.write_jsonl(f"{a.out}/sft.jsonl", out["sft"])
    D.write_jsonl(f"{a.out}/pairs.jsonl", out["pairs"])
    D.write_jsonl(f"{a.out}/eval.jsonl", out["eval"])
    D.write_jsonl(f"{a.out}/stats.json", [out["stats"]])
    print(json.dumps(out["stats"], ensure_ascii=False))
    print(f"sft={len(out['sft'])} pairs={len(out['pairs'])} eval={len(out['eval'])} -> {a.out}")


if __name__ == "__main__":
    main()
