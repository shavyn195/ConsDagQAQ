#!/usr/bin/env python
"""Full synthetic-data certification; this is not a learned-compiler score."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import _bootstrap  # noqa
from cmdpo.data import read_jsonl, prompt_ids
from ciptlib import pairs
from ciptlib.compiler import compiler_examples, retained_pairs
from ciptlib.edits import canonical_script, apply_edits
from ciptlib.train import PLANNER_SYSTEM, COMPILER_SYSTEM


def audit(path, tokenizer=None, *, cfg=None):
    rows = read_jsonl(path)
    checks = {}
    if cfg is not None:
        from ciptlib.quality import check_source
        from cmdpo.data import set_chat_kwargs
        if not tokenizer or cfg.model_path("cipt.compiler") != cfg.model_path("cipt.planner"):
            raise ValueError("The 5090 audit requires the shared compiler/planner tokenizer")
        source = Path(cfg.model_path("cipt.compiler"))
        offline = Path("models/.hf_home/tokenizer-Qwen3-4B-Instruct-2507")
        if Path(tokenizer).resolve() != source.resolve() and not (
            not source.is_dir() and source.name == "Qwen3-4B-Instruct-2507"
            and Path(tokenizer).resolve() == offline.resolve() and (offline/"tokenizer.json").is_file()
        ):
            raise ValueError("Wrong CIPT tokenizer")
        set_chat_kwargs(cfg)
        checks["source"] = check_source(rows, cfg.get("budget.cipt_seed"), cfg.get("budget.cipt_worlds"))
    if not rows or any(r.get("protocol") != pairs.PROTOCOL for r in rows):
        raise ValueError("Missing/current protocol data required")
    if len({r["id"] for r in rows}) != len(rows) or len({r["seed"] for r in rows}) != len(rows):
        raise ValueError("Duplicate pair/world identity")
    oracle = {r["id"]: {f"c_{c}_{form}": r[f"c_{c}"] for c in ("0", "1")
                       for form in ("explicit", "implicit")} for r in rows}
    kept, stats = retained_pairs(rows, oracle)
    if len(kept) != len(rows):
        raise ValueError(f"Synthetic reversal certification failed: {stats}")
    depths = Counter()
    planner_specs = []
    ties = Counter()
    for row in rows:
        world = pairs.load_world(row)
        pool, _ = pairs._candidate_pool(world,dict(tool.rsplit("_",1) for tool in row["baseline"]))
        for side,key in enumerate(("a", "b")):
            winners = pairs.optimal_workflows(pool,world,row[f"c_{side}"])
            if (row[key],row[f"d_{key}"]) not in winners:
                raise ValueError(f"Nonoptimal label: {row['id']}")
            if len(winners)>1:
                ties[f"{row['kind']}/{side}"] += 1
            script = canonical_script(world, row["baseline"], row[key])
            if len(script) != row[f"d_{key}"] or apply_edits(world, row["baseline"], script) != row[key]:
                raise ValueError(f"Canonical roundtrip failure: {row['id']}")
            depths[f"{row['kind']}/d={len(script)}"] += 1
            for c in ("0", "1"):
                prompt = pairs.planner_context(row, c, "", row[f"c_{c}"])
                planner_specs.append((prompt, json.dumps(script)))
    lengths = {}
    if tokenizer:
        from common.modeling import load_tokenizer
        tok = load_tokenizer(tokenizer)
        if cfg is not None:
            from ciptlib.quality import certify_sequences
            checks["sequences"] = certify_sequences(rows, tok, cfg, "gold")
        for name, specs, system in (("planner", planner_specs, PLANNER_SYSTEM),
                                     ("compiler", [(r["prompt"], r["target"]) for r in compiler_examples(rows)], COMPILER_SYSTEM)):
            ns = [len(prompt_ids(tok, system, p)) + len(tok(t, add_special_tokens=False)["input_ids"]) + 1 for p, t in specs]
            lengths[name] = {"max": max(ns), "n": len(ns), "over_2048": sum(n > 2048 for n in ns)}
            if lengths[name]["over_2048"]:
                raise ValueError(f"max_len=2048 insufficient for {name}")
    split = max(1, len(rows) // 5)
    return {**checks, "protocol": pairs.PROTOCOL, "n": len(rows), "train": len(rows) - split, "heldout": split,
            "by_kind": dict(Counter(r["kind"] for r in rows)),
            "reversal": dict(Counter(r["reversal"] for r in rows)), "depths": dict(sorted(depths.items())),
            "multiple_optima_by_kind_side":dict(ties), "synthetic_oracle_certification": stats, "tokenizer": tokenizer, "lengths": lengths,
            "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--tokenizer")
    ap.add_argument("--device-config", help="Replay the complete budgeted CIPT split and real encodings")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    from common.device_config import load_device_config
    cfg = load_device_config(args.device_config) if args.device_config else None
    result = audit(args.data, args.tokenizer, cfg=cfg)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
