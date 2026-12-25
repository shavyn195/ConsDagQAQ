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


def audit(path, tokenizer=None):
    rows = read_jsonl(path)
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
        for name, specs, system in (("planner", planner_specs, PLANNER_SYSTEM),
                                     ("compiler", [(r["prompt"], r["target"]) for r in compiler_examples(rows)], COMPILER_SYSTEM)):
            ns = [len(prompt_ids(tok, system, p)) + len(tok(t, add_special_tokens=False)["input_ids"]) + 1 for p, t in specs]
            lengths[name] = {"max": max(ns), "n": len(ns), "over_2048": sum(n > 2048 for n in ns)}
            if lengths[name]["over_2048"]:
                raise ValueError(f"A800 max_len=2048 insufficient for {name}")
    split = max(1, len(rows) // 5)
    return {"protocol": pairs.PROTOCOL, "n": len(rows), "train": len(rows) - split, "heldout": split,
            "by_kind": dict(Counter(r["kind"] for r in rows)),
            "reversal": dict(Counter(r["reversal"] for r in rows)), "depths": dict(sorted(depths.items())),
            "multiple_optima_by_kind_side":dict(ties), "synthetic_oracle_certification": stats, "tokenizer": tokenizer, "lengths": lengths,
            "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--tokenizer")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    result = audit(args.data, args.tokenizer)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))
