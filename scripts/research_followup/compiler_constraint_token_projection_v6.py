"""CPU audit for a sign-safe, residual constraint-token projection.

Functional advantage is the anchor.  Constraint advantage contributes only as
a within-functional-stratum residual on the top-level ``constraints`` field.
The residual scale is bounded per group so it cannot reverse a non-zero
functional advantage.  Whitening is scale-only because a mean shift can
reverse small functional token advantages after localization.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
from collections import Counter, defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.research_followup.compiler_constraint_token_projection_diagnostic import completion_tokens


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sign(value: float, tol: float = 1e-10) -> int:
    return 1 if value > tol else -1 if value < -tol else 0


def order_changes(left, right):
    return sum(sign(a - b) != sign(c - d)
               for a, b, c, d in zip(left[::2], left[1::2], right[::2], right[1::2]))


def projected_group(members, masks, alpha_cap=0.25):
    fs = [float(row["functional_advantage"]) for row in members]
    cs = [float(row["constraint_advantage"]) for row in members]
    variable_f = len({round(v, 12) for v in fs}) > 1
    out = []
    residuals = []
    if variable_f:
        strata = defaultdict(list)
        for i, f in enumerate(fs):
            strata[round(f, 12)].append(i)
        for i, c in enumerate(cs):
            idx = strata[round(fs[i], 12)]
            residuals.append(c - statistics.mean(cs[j] for j in idx))
        limits = []
        for i, residual in enumerate(residuals):
            coverage = sum(masks[i]) / max(len(masks[i]), 1)
            if not masks[i] or coverage <= 0 or residual == 0 or fs[i] == 0:
                continue
            # A masked token receives residual/coverage; keep its sign aligned
            # with the functional anchor with a small positive margin.
            if sign(fs[i]) != sign(fs[i] + alpha_cap * residual / coverage):
                limits.append(0.9 * abs(fs[i]) * coverage / abs(residual))
        alpha = min([alpha_cap, *limits]) if limits else alpha_cap
        for i, (f, residual, mask) in enumerate(zip(fs, residuals, masks)):
            coverage = sum(mask) / max(len(mask), 1)
            local = alpha * residual / coverage if coverage > 0 else 0.0
            out.append([f + local if marked else f for marked in mask])
        return out, dict(variable_functional=True, alpha=alpha, residuals=residuals)

    # When functional outcomes tie, the constraint channel is the only
    # informative ranking.  Localize it while preserving each row's mean.
    for c, mask in zip(cs, masks):
        coverage = sum(mask) / max(len(mask), 1)
        out.append([c / coverage if marked and coverage > 0 else 0.0 for marked in mask])
    return out, dict(variable_functional=False, alpha=1.0, residuals=cs)


def diagnose(path: Path, tokenizer) -> dict:
    rows = [json.loads(line) for line in path.open(encoding="utf8") if line.strip()]
    groups = defaultdict(list)
    for row in rows:
        _, mask, meta = completion_tokens(tokenizer, row)
        row = dict(row)
        row["_mask"] = mask
        row["_fallback"] = meta["fallback"]
        groups[row["sample_id"]].append(row)
    counts = Counter()
    token_values = []
    control_values = []
    priority_bad = 0
    priority_total = 0
    order_change_total = 0
    within_f_comparable = 0
    within_f_concordant = 0
    sequence_mean_drift = []
    fallback = Counter()
    for sample_id, members in sorted(groups.items()):
        masks = [r["_mask"] for r in members]
        projected, meta = projected_group(members, masks)
        controls = [[float(r["token_advantage_vector"][i]) for i in range(len(r["completion"]))]
                    for r in members]
        separate = [float(r["advantage_pre_whiten"]) for r in members]
        candidate_means = [statistics.mean(v) if v else 0.0 for v in projected]
        sequence_mean_drift.extend(abs(a - b) for a, b in zip(candidate_means,
                                                               [float(r["functional_advantage"]) if meta["variable_functional"]
                                                                else float(r["constraint_advantage"]) for r in members]))
        for row, mask, values, control in zip(members, masks, projected, controls):
            fallback[row["_fallback"]] += row["_fallback"] is not None
            f = float(row["functional_advantage"])
            if abs(f) > 1e-10:
                priority_total += len(values)
                priority_bad += sum(sign(v) != sign(f) for v in values)
            token_values.extend(values)
            control_values.extend(control)
        # Compare ordering using row means; only count non-tied functional pairs.
        for i, left in enumerate(members):
            for j in range(i + 1, len(members)):
                right = members[j]
                fi, fj = float(left["functional_advantage"]), float(right["functional_advantage"])
                if abs(fi - fj) <= 1e-10:
                    ci, cj = float(left["constraint_advantage"]), float(right["constraint_advantage"])
                    if abs(ci - cj) > 1e-10:
                        within_f_comparable += 1
                        pv = statistics.mean(projected[i]) - statistics.mean(projected[j])
                        if pv * (ci - cj) > 0:
                            within_f_concordant += 1
                # Separate baseline uses the recorded scalar advantage.
                pv = statistics.mean(projected[i]) - statistics.mean(projected[j])
                sv = separate[i] - separate[j]
                order_change_total += sign(pv) != sign(sv)
        counts["groups"] += 1
        counts["functional_variable_groups"] += meta["variable_functional"]
        counts["projected_variable_groups"] += len({round(x, 12) for x in candidate_means}) > 1
    scale = math.sqrt(sum((v - statistics.mean(token_values)) ** 2 for v in token_values) /
                      max(len(token_values), 1)) if token_values else 0.0
    # Scale-only whitening preserves every token sign; record it explicitly.
    result = {
        "status": "PASS_WITH_FALLBACK" if fallback else "PASS",
        "source": str(path), "source_sha256": digest(path),
        "rows": len(rows), "counts": dict(counts),
        "fallback_rows": dict(fallback),
        "candidate": {
            "order_changes_vs_separate": order_change_total,
            "within_functional_comparable": within_f_comparable,
            "within_functional_concordant": within_f_concordant,
            "within_functional_concordance": within_f_concordant / max(within_f_comparable, 1),
            "functional_priority_token_conflicts": priority_bad,
            "functional_priority_token_total": priority_total,
            "functional_priority_conflict_rate": priority_bad / max(priority_total, 1),
            "mean_anchor_drift": statistics.mean(sequence_mean_drift) if sequence_mean_drift else 0.0,
            "scale_only_whitening": True,
            "token_scale": scale,
        },
        "gpu_followup_gate": bool(counts["functional_variable_groups"] and
                                   priority_bad == 0 and order_change_total >= 8 and
                                   within_f_comparable > 0),
        "gate_rule": "functional variation, zero token priority conflicts, >=8 ordering changes, and within-functional comparisons",
    }
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", type=Path, default=ROOT / "models/Qwen3-0.6B")
    parser.add_argument("--input-root", type=Path,
                        default=ROOT / "outputs/compiler_reward_evidence_20261129_v1/factorial/results")
    parser.add_argument("--out", type=Path,
                        default=ROOT / "outputs/compiler_constraint_token_projection_20261130_v6")
    args = parser.parse_args()
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    args.out.mkdir(parents=True, exist_ok=False)
    arms = {}
    for arm in ("separate_plain", "separate_whiten"):
        arms[arm] = diagnose(args.input_root / arm / "rollouts.jsonl", tokenizer)
    output = {"method": "sign-safe functional-anchor residual constraint-token projection",
              "arms": arms,
              "gpu_followup_gate": all(v["gpu_followup_gate"] for v in arms.values())}
    (args.out / "diagnostic.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps({"status": "PASS", "gpu_followup_gate": output["gpu_followup_gate"],
                      "arms": {k: v["candidate"] for k, v in arms.items()}}))


if __name__ == "__main__":
    main()
