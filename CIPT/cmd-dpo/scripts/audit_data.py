#!/usr/bin/env python
"""Recheck every stored pair against its regenerated, domain-specific KB."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

import _bootstrap  # noqa: F401
from cmdpo import retail, synthesis
from cmdpo.data import read_jsonl
from cmdpo.evaluate import score_outputs
from cmdpo.schema import parse_plan
from cmdpo.verifier import verify_travel


def audit(directory: Path, tokenizer=None, max_len=4096) -> dict:
    pairs = read_jsonl(directory / "pairs.jsonl")
    sft = read_jsonl(directory / "sft.jsonl")
    evals = read_jsonl(directory / "eval.jsonl")
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    world_kwargs = manifest.get("travel_world_kwargs", {})
    def build_travel(seed):
        return synthesis.build_instance(seed, world_kwargs)
    def build_retail(seed):
        return retail.build_instance(seed, manifest.get("retail_world_kwargs", {}))
    errors, counts, kinds = [], Counter(), Counter()
    train_keys = {(p.get("domain", "travel"), p["seed"]) for p in pairs}
    eval_keys = {(p.get("domain", "travel"), p["seed"]) for p in evals}
    if train_keys & eval_keys:
        errors.append("train/eval world overlap")
    if len(train_keys) != len(pairs):
        errors.append("duplicate pair worlds")
    if train_keys != {(r.get("domain", "travel"), r["seed"]) for r in sft}:
        errors.append("SFT is not exactly the verified winners")
    if len({r["id"] for r in evals}) != len(evals):
        errors.append("duplicate eval IDs")
    sft_targets = {(r.get("domain", "travel"), r["seed"]): r["target"] for r in sft}
    for p in pairs:
        domain = p.get("domain", "travel")
        build, parse, verify = ((build_retail, retail.parse_plan, retail.verify_retail) if domain == "retail" else
                                (build_travel, parse_plan, verify_travel))
        inst = build(p["seed"])
        if inst is None:
            errors.append(f"{p['id']}: world regeneration failed")
            continue
        for name, expected in (("chosen", True), ("rejected", False)):
            plan, err = parse(p[name]["text"])
            if err:
                errors.append(f"{p['id']}/{name}: {err}")
                continue
            v = verify(plan, p["profile"], inst["kb"], active=p["profile"].get("active"))
            if v.feasible != expected:
                errors.append(f"{p['id']}/{name}: wrong feasibility")
            if abs(plan.total_stated_cost - sum(it.stated_price for it in plan.items)) > 1e-5:
                errors.append(f"{p['id']}/{name}: inconsistent stated total")
            if name == "rejected":
                vn = verify(plan, p["profile"], inst["kb"], active=p["profile"].get("active"), severity_mode="normalized")
                if abs(v.delta_v - p["delta_v"]) > 1e-8 or abs(vn.delta_v - p["delta_v_norm"]) > 1e-8:
                    errors.append(f"{p['id']}: stale severity")
        if sft_targets.get((domain, p["seed"])) != p["chosen"]["text"]:
            errors.append(f"{p['id']}: SFT target differs from winner")
        counts[domain] += 1
        kinds[f"{domain}/{p['edit_kind']}"] += 1
    eval_outputs = []
    for row in evals:
        build = build_retail if row.get("domain") == "retail" else build_travel
        inst = build(row["seed"])
        if inst is None or inst["kb"] != row["kb"] or inst["profile"] != row["profile"]:
            errors.append(f"{row['id']}: eval world differs from source")
        eval_outputs.append(inst["gold"].render() if inst else "")
    oracle = score_outputs(evals, eval_outputs)
    if oracle["pr"] != 1 or oracle["dr"] != 1:
        errors.append("held-out oracle schema/verifier failure")
    lengths = {}
    if tokenizer:
        from transformers import AutoTokenizer
        from cmdpo.data import prompt_ids
        tok = AutoTokenizer.from_pretrained(tokenizer)
        for domain in counts:
            for split, records in (("sft", sft), ("pairs", pairs)):
                lens = []
                for row in records:
                    if row.get("domain", "travel") != domain:
                        continue
                    n_prompt = len(prompt_ids(tok, row["system_prompt"], row["query"]))
                    targets = [row["target_with_trace"]] if split == "sft" else [row[k]["text"] for k in ("chosen", "rejected")]
                    lens.append(n_prompt + max(len(tok(t, add_special_tokens=False)["input_ids"]) for t in targets) + 1)
                lengths[f"{domain}/{split}"] = {"n": len(lens), "max": max(lens), "over_max_len": sum(n > max_len for n in lens)}
                if any(n > max_len for n in lens):
                    errors.append(f"{domain}/{split}: examples exceed max_len={max_len}")
    return {"ok": not errors, "errors": errors, "pairs": len(pairs), "sft": len(sft), "eval": len(evals),
            "by_domain": dict(counts), "by_kind": dict(kinds), "train_eval_overlap": len(train_keys & eval_keys),
            "oracle_pr": oracle["pr"], "oracle_by_domain": oracle["by_domain"],
            "tokenizer": tokenizer, "max_len": max_len, "lengths": lengths,
            "sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(directory.glob("*.jsonl"))}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--tokenizer")
    ap.add_argument("--max-len", type=int, default=4096)
    ap.add_argument("--output", type=Path)
    a = ap.parse_args()
    result = audit(a.data, a.tokenizer, a.max_len)
    dest = a.output or a.data / "audit.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**result, "errors": result["errors"][:10], "error_count": len(result["errors"])}, ensure_ascii=True))
    raise SystemExit(0 if result["ok"] else 1)
