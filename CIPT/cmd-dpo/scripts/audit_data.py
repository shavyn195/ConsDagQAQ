#!/usr/bin/env python
"""Recheck every stored pair against its regenerated, domain-specific KB."""
import argparse
from collections import Counter
import math
import hashlib
import json
from pathlib import Path

import _bootstrap  # noqa: F401
from cmdpo import retail, synthesis
from cmdpo.data import read_jsonl
from cmdpo.evaluate import score_outputs
from cmdpo.schema import parse_plan
from cmdpo.verifier import verify_travel, soft_score


def token_distance(a, b):
    """Exact unit-cost token Levenshtein distance using Myers' bit vectors."""
    if len(a) > len(b):
        a, b = b, a
    if not a:
        return len(b)
    eq = {}
    for i, token in enumerate(a):
        eq[token] = eq.get(token, 0) | (1 << i)
    score, high = len(a), 1 << (len(a) - 1)
    positive, negative = -1, 0
    for token in b:
        match = eq.get(token, 0)
        vertical = match | negative
        horizontal = (((match & positive) + positive) ^ positive) | match
        plus = negative | ~(horizontal | positive)
        minus = positive & horizontal
        score += int(bool(plus & high)) - int(bool(minus & high))
        plus = (plus << 1) | 1
        minus <<= 1
        positive = minus | ~(vertical | plus)
        negative = plus & vertical
    return score


def edit_profile(winner, loser):
    """Item-level sequence distance includes timing edits. Entity distance counts DB-key edits."""
    def seq(plan, keys):
        return [x.db_lookup_key if keys else tuple(sorted(vars(x).items())) for x in plan.items]
    return {name:token_distance(seq(winner,keys),seq(loser,keys)) for name,keys in
            (("entities",True),("items",False))}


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
    pair_stats = {}
    train_keys = {(p.get("domain", "travel"), p["seed"]) for p in pairs}
    eval_keys = {(p.get("domain", "travel"), p["seed"]) for p in evals}
    if train_keys & eval_keys:
        errors.append("train/eval world overlap")
    if len(train_keys) != len(pairs):
        errors.append("duplicate pair worlds")
    if len(sft) != len(pairs) or train_keys != {(r.get("domain", "travel"), r["seed"]) for r in sft}:
        errors.append("SFT is not exactly the verified winners")
    if len({r["id"] for r in evals}) != len(evals):
        errors.append("duplicate eval IDs")
    for domain in sorted({p.get("domain", "travel") for p in pairs}):
        selected = [p for p in pairs if p.get("domain", "travel") == domain]
        raw = [float(p["delta_v"]) for p in selected]
        norm = [float(p["delta_v_norm"]) for p in selected]
        pair_stats[domain] = {
            "n": len(selected),
            "mean_raw_delta_v": sum(raw) / max(1, len(raw)),
            "mean_normalized_delta_v": sum(norm) / max(1, len(norm)),
            "raw_delta_v_quantiles": {
                "p50": sorted(raw)[(len(raw) - 1) // 2] if raw else None,
                "p90": sorted(raw)[int((len(raw) - 1) * .9)] if raw else None,
                "p95": sorted(raw)[int((len(raw) - 1) * .95)] if raw else None,
            },
            "edit_kind_counts": dict(Counter(p["edit_kind"] for p in selected)),
            "by_edit_kind": {
                kind: {
                    "n": len(group),
                    "mean_raw_delta_v": sum(float(p["delta_v"]) for p in group) / len(group),
                    "mean_normalized_delta_v": sum(float(p["delta_v_norm"]) for p in group) / len(group),
                }
                for kind in sorted({p["edit_kind"] for p in selected})
                for group in [[p for p in selected if p["edit_kind"] == kind]]
            },
        }
    total_mismatches = Counter()
    robustness = Counter()
    edits = Counter()
    sft_targets = {(r.get("domain", "travel"), r["seed"]): r for r in sft}
    for p in pairs:
        domain = p.get("domain", "travel")
        build, parse, verify = ((build_retail, retail.parse_plan, retail.verify_retail) if domain == "retail" else
                                (build_travel, parse_plan, verify_travel))
        inst = build(p["seed"])
        if inst is None:
            errors.append(f"{p['id']}: world regeneration failed")
            continue
        if p.get("hard_ok") is not True:
            errors.append(f"{p['id']}: invalid soft gate")
        target = sft_targets.get((domain, p["seed"]), {})
        if any(p[k] != inst[k] for k in ("profile", "prefs", "system_prompt")):
            errors.append(f"{p['id']}: prompt or constraints differ from source")
        if any(p[k] != target.get(k) for k in ("profile", "prefs", "system_prompt", "query")):
            errors.append(f"{p['id']}: SFT input differs from preference input")
        if not target.get("target_with_trace", "").endswith(p["chosen"]["text"]):
            errors.append(f"{p['id']}: trace target differs from winner")
        for name, expected in (("chosen", True), ("rejected", False)):
            plan, err = parse(p[name]["text"])
            if err:
                errors.append(f"{p['id']}/{name}: {err}")
                continue
            v = verify(plan, p["profile"], inst["kb"], active=p["profile"].get("active"))
            if domain == "travel":
                strict = verify(plan, p["profile"], inst["kb"], validation="robustness")
                robustness[name+"_n"] += 1
                robustness[name+"_paper_pass"] += int(v.feasible)
                robustness[name+"_robustness_pass"] += int(strict.feasible)
                robustness[name+"_disagreement"] += int(strict.feasible != v.feasible)
                if name == "chosen" and manifest.get("generation") in ("rtmed_strict_v13","rtmed_one_v13","rtmed_strict_v15","rtmed_one_v15") and not strict.feasible:
                    errors.append(f"{p['id']}: travel robustness gate failed")
            scorer = retail.soft_score if domain == "retail" else soft_score
            if not math.isclose(scorer(plan, p["prefs"], inst["kb"]), p[name]["soft"], abs_tol=1e-8):
                errors.append(f"{p['id']}/{name}: stale soft preference")
            if v.feasible != expected:
                errors.append(f"{p['id']}/{name}: wrong feasibility")
            if abs(plan.total_stated_cost - sum(it.stated_price for it in plan.items)) > 1e-5:
                total_mismatches[f"{domain}/{name}"] += 1
                if manifest.get("protocol") != "rtmed_v1":
                    errors.append(f"{p['id']}/{name}: inconsistent stated total")
            if name == "rejected":
                vn = verify(plan, p["profile"], inst["kb"], active=p["profile"].get("active"), severity_mode="normalized")
                if v.delta_v <= 0:
                    errors.append(f"{p['id']}: missing measurable violation")
                if not math.isclose(v.delta_v, p["delta_v"], abs_tol=1e-8) or not math.isclose(vn.delta_v, p["delta_v_norm"], abs_tol=1e-8):
                    errors.append(f"{p['id']}: stale severity")
        winner, loser = (parse(p[k]["text"])[0] for k in ("chosen","rejected"))
        if winner and loser:
            delta = edit_profile(winner,loser)
            if (domain=="travel" and manifest.get("generation") in ("rtmed_one_v13","rtmed_one_v15")
                    and manifest.get("mode")=="minimal" and delta["items"] != 1):
                errors.append(f"{p['id']}: expected exactly one changed travel item")
            edits[f"{domain}/{p['edit_kind']}/items_{delta['items']}"] += 1
            edits[f"{domain}/{p['edit_kind']}/entities_{delta['entities']}"] += 1
        if target.get("target") != p["chosen"]["text"]:
            errors.append(f"{p['id']}: SFT target differs from winner")
        counts[domain] += 1
        kinds[f"{domain}/{p['edit_kind']}"] += 1
    eval_outputs = []
    for row in evals:
        build = build_retail if row.get("domain") == "retail" else build_travel
        inst = build(row["seed"])
        if inst and manifest.get("generation") in {"dual_qwen_s8_reconciled_1600", "dual_qwen_s9_dates_1600", "dual_qwen_s10_preference_matched_1600","dual_qwen_s11_transit_1600", "dual_qwen_s12_transit_balanced_1600"}:
            from s8_queries import query
            inst = dict(inst, query=query(row["domain"], row["seed"], inst["profile"], inst["prefs"]))
        if inst is None or any(inst[k] != row.get(k) for k in ("kb","profile","prefs","query","system_prompt")):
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
        pair_token_gaps = Counter()
        pair_token_gap_sum = Counter()
        pair_edit_distance_sum = Counter()
        for domain in counts:
            for split, records in (("sft", sft), ("pairs", pairs)):
                lens = []
                for row in records:
                    if row.get("domain", "travel") != domain:
                        continue
                    n_prompt = len(prompt_ids(tok, row["system_prompt"], row["query"]))
                    targets = [row["target_with_trace"]] if split == "sft" else [row[k]["text"] for k in ("chosen", "rejected")]
                    tokenized = tok(targets, add_special_tokens=False)["input_ids"]
                    target_lens = list(map(len, tokenized))
                    lens.append(n_prompt + max(target_lens) + 1)
                    if split == "pairs":
                        pair_token_gap_sum[domain] += abs(target_lens[0] - target_lens[1])
                        pair_edit_distance_sum[domain] += token_distance(*tokenized)
                        pair_token_gaps[domain] += 1
                lengths[f"{domain}/{split}"] = {"n": len(lens), "max": max(lens), "over_max_len": sum(n > max_len for n in lens)}
                if any(n > max_len for n in lens):
                    errors.append(f"{domain}/{split}: examples exceed max_len={max_len}")
        for domain in counts:
            pair_stats[domain]["mean_absolute_pair_token_gap"] = (
                pair_token_gap_sum[domain] / max(1, pair_token_gaps[domain]))
            pair_stats[domain]["mean_aligned_token_edit_distance"] = (
                pair_edit_distance_sum[domain] / max(1, pair_token_gaps[domain]))
            pair_stats[domain]["tokenizer"] = tokenizer
            pair_stats[domain]["token_edit_distance_definition"] = (
                "Exact token Levenshtein distance with unit insertion, deletion and substitution costs")
    stats_path = directory / "stats.json"
    generation_stats = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.exists() else None
    return {"ok": not errors, "errors": errors, "pairs": len(pairs), "sft": len(sft), "eval": len(evals),
            "travel_verifier_sensitivity": dict(robustness), "edit_histogram":dict(edits),
            "stated_total_mismatches": dict(total_mismatches),
            "by_domain": dict(counts), "by_kind": dict(kinds), "train_eval_overlap": len(train_keys & eval_keys),
            "pair_distribution": pair_stats, "generation_stats": generation_stats,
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
