"""CPU diagnostic for field-level partial credit on saved compiler rollouts.

The diagnostic preserves the existing core reward (type+params) and only asks
whether state/scope/severity matches add within-group ordering information.
It is exploratory evidence from training rollouts, not a held-out result.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import permutations
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from common import read_rows, sha  # noqa: E402
from run_e1 import constraint_key, core_key  # noqa: E402


FIELDS = ("state", "scope", "severity")
FIELD_INDEX = {"state": 1, "scope": 3, "severity": 2}


def _field_matches(predicted: dict, gold: dict) -> dict[str, int]:
    pred_key = constraint_key(predicted)
    gold_key = constraint_key(gold)
    return {
        field: int(pred_key[index] == gold_key[index])
        for field, index in FIELD_INDEX.items()
    }


def _best_core_pairing(predicted: list[dict], gold: list[dict]) -> list[tuple[dict, dict]]:
    """Pair equal core keys, maximizing field matches with deterministic ties."""
    pairs: list[tuple[dict, dict]] = []
    pred_by_key: dict[tuple, list[dict]] = defaultdict(list)
    gold_by_key: dict[tuple, list[dict]] = defaultdict(list)
    for item in predicted:
        pred_by_key[core_key(item)].append(item)
    for item in gold:
        gold_by_key[core_key(item)].append(item)
    for key in sorted(set(pred_by_key) & set(gold_by_key), key=repr):
        preds = pred_by_key[key]
        golds = gold_by_key[key]
        if len(preds) <= len(golds):
            best = max(
                permutations(golds, len(preds)),
                key=lambda perm: (
                    sum(sum(_field_matches(p, g).values()) for p, g in zip(preds, perm)),
                    tuple(repr(g) for g in perm),
                ),
            )
            pairs.extend(zip(preds, best))
        else:
            best = max(
                permutations(preds, len(golds)),
                key=lambda perm: (
                    sum(sum(_field_matches(p, g).values()) for p, g in zip(perm, golds)),
                    tuple(repr(p) for p in perm),
                ),
            )
            pairs.extend(zip(best, golds))
    return pairs


def score_item(row: dict, item: dict) -> dict:
    parsed = item.get("plan")
    predicted = [] if parsed is None else list(parsed.get("constraints", []))
    gold = list(row["gold"]["constraints"])
    pairs = _best_core_pairing(predicted, gold)
    matched = len(pairs)
    fields = {
        field: sum(_field_matches(pred, expected)[field] for pred, expected in pairs)
        for field in FIELDS
    }
    total = sum(fields.values())
    denominator = 3 * matched
    partial = total / denominator if denominator else 0.0
    return {
        "core_reward": float(item["signal"]["semantic"]),
        "strict_reward": float(item.get("strict_semantic", item["signal"].get("strict_semantic", 0.0))),
        "functional_reward": float(item["signal"]["functional"]),
        "partial_credit": partial,
        "matched_core": matched,
        "predicted_constraints": len(predicted),
        "gold_constraints": len(gold),
        "field_matches": fields,
        "field_credit": {
            field: (fields[field] / matched if matched else 0.0) for field in FIELDS
        },
    }


def strict_f1(row: dict, item: dict) -> float:
    parsed = item.get("plan")
    if parsed is None:
        return 0.0
    predicted = Counter(constraint_key(c) for c in parsed.get("constraints", []))
    gold = Counter(constraint_key(c) for c in row["gold"]["constraints"])
    denominator = sum(predicted.values()) + sum(gold.values())
    return 2 * sum((predicted & gold).values()) / denominator if denominator else 1.0


def self_test() -> dict:
    constraint = {
        "type": "budget",
        "state": "explicit",
        "severity": "high",
        "scope": ["role:a", "role:b"],
        "params": {"limit": 3},
    }
    row = {"gold": {"constraints": [constraint]}}
    item = {"plan": {"constraints": [deepcopy(constraint)]},
            "signal": {"semantic": 1.0, "functional": 1.0}}
    assert score_item(row, item)["partial_credit"] == 1.0
    for field, value in (("state", "implicit"), ("scope", ["role:a"]), ("severity", "medium")):
        changed = deepcopy(item)
        changed["plan"]["constraints"][0][field] = value
        assert score_item(row, changed)["partial_credit"] == 2 / 3
        assert strict_f1(row, changed) == 0.0
    reordered = deepcopy(item)
    reordered["plan"]["constraints"][0]["scope"].reverse()
    assert score_item(row, reordered)["partial_credit"] == 1.0
    unmatched = deepcopy(item)
    unmatched["plan"]["constraints"][0]["type"] = "deadline"
    assert score_item(row, unmatched)["partial_credit"] == 0.0
    return {"status": "PASS", "analytic_field_credit": True, "scope_order_invariance": True,
            "core_mismatch_zero_credit": True}


def _pairwise_order_stats(group: list[dict], left: str, right: str) -> tuple[int, int, int]:
    comparable = concordant = discordant = 0
    for i, first in enumerate(group):
        for second in group[i + 1 :]:
            delta_left = first[left] - second[left]
            delta_right = first[right] - second[right]
            if abs(delta_left) <= 1e-12 or abs(delta_right) <= 1e-12:
                continue
            comparable += 1
            if delta_left * delta_right > 0:
                concordant += 1
            else:
                discordant += 1
    return comparable, concordant, discordant


def diagnose_arm(path: Path, rows: dict[str, dict]) -> dict:
    items = []
    for raw in read_rows(path):
        row = rows[raw["sample_id"]]
        score = score_item(row, raw)
        score["strict_reward"] = strict_f1(row, raw)
        items.append({"sample_id": raw["sample_id"], "draw": raw["draw"], **score})

    groups: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        groups[item["sample_id"]].append(item)
    if not groups or any(len(group) != 4 for group in groups.values()):
        raise ValueError(f"{path}: expected complete G4 groups")

    counts = Counter()
    field_counts = Counter()
    pairwise = Counter()
    examples = []
    for sample_id, group in sorted(groups.items()):
        core_values = {round(x["core_reward"], 12) for x in group}
        strict_values = {round(x["strict_reward"], 12) for x in group}
        partial_values = {round(x["partial_credit"], 12) for x in group}
        counts["groups"] += 1
        counts["core_constant_groups"] += len(core_values) == 1
        counts["strict_variable_groups"] += len(strict_values) > 1
        counts["partial_variable_groups"] += len(partial_values) > 1
        counts["strict_constant_partial_variable_groups"] += len(strict_values) == 1 and len(partial_values) > 1
        counts["strict_variable_partial_variable_groups"] += len(strict_values) > 1 and len(partial_values) > 1
        if len(core_values) == 1 and len(partial_values) > 1:
            counts["core_constant_partial_variable_groups"] += 1
        if len(core_values) == 1 and len(strict_values) == 1 and len(partial_values) == 1:
            counts["all_three_constant_groups"] += 1
        if len(core_values) == 1 and len(strict_values) == 1 and len(partial_values) > 1:
            counts["partial_only_new_information_groups"] += 1
            if len(examples) < 8:
                examples.append({"sample_id": sample_id, "rows": group})
        if len(core_values) == 1 and len(strict_values) > 1 and len(partial_values) == 1:
            counts["strict_only_information_groups"] += 1
        for field in FIELDS:
            values = {round(x["field_credit"][field], 12) for x in group}
            counts[f"{field}_variable_groups"] += len(values) > 1
            field_counts[f"{field}_matches"] += sum(x["field_matches"][field] for x in group)
            field_counts[f"{field}_matched_core_denominator"] += sum(x["matched_core"] for x in group)
            if len(core_values) == 1 and len(values) > 1:
                counts[f"core_constant_{field}_variable_groups"] += 1
        comp, con, dis = _pairwise_order_stats(group, "partial_credit", "strict_reward")
        pairwise.update({"strict_comparable_pairs": comp, "strict_concordant_pairs": con, "strict_discordant_pairs": dis})
        comp, con, dis = _pairwise_order_stats(group, "partial_credit", "functional_reward")
        pairwise.update({"functional_comparable_pairs": comp, "functional_concordant_pairs": con, "functional_discordant_pairs": dis})

    functional_conflicts = pairwise["functional_discordant_pairs"]
    functional_comparable = pairwise["functional_comparable_pairs"]
    return {
        "source": str(path),
        "source_sha256": sha(path),
        "rollouts": len(items),
        "counts": dict(counts),
        "field_counts": dict(field_counts),
        "pairwise_order": dict(pairwise),
        "strict_concordance_rate": (
            pairwise["strict_concordant_pairs"] / pairwise["strict_comparable_pairs"]
            if pairwise["strict_comparable_pairs"] else None
        ),
        "functional_conflict_rate": (
            functional_conflicts / functional_comparable if functional_comparable else None
        ),
        "examples": examples,
        "scope": "Training rollouts under evolving policies; exploratory signal diagnostic, not held-out evidence.",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT / "outputs/compiler_reward_evidence_20261129_v1")
    parser.add_argument("--train", type=Path, default=ROOT / "data/processed_v5/train.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "outputs/compiler_reward_evidence_20261129_v1/partial_credit_diagnostic.json")
    args = parser.parse_args()
    checks = self_test()
    rows = {row["sample_id"]: row for row in read_rows(args.train)}
    results = {}
    for path in sorted((args.root / "factorial" / "results").glob("*/rollouts.jsonl")):
        results[f"factorial/{path.parent.name}"] = diagnose_arm(path, rows)
    for path in sorted((args.root / "semantic" / "results").glob("*/rollouts.jsonl")):
        results[f"semantic/{path.parent.name}"] = diagnose_arm(path, rows)
    for path in sorted((args.root / "conditional" / "results").glob("*/rollouts.jsonl")):
        results[f"conditional/{path.parent.name}"] = diagnose_arm(path, rows)
    output = {
        "status": "PASS",
        "python": sys.version.split()[0],
        "self_test": checks,
        "fields": list(FIELDS),
        "matching": "equal type+params pairs, deterministic maximum field-match pairing",
        "arms": results,
        "gpu_followup_gate": False,
        "gate_rule": "Diagnostic alone cannot launch GPU; require partial-only groups in every target arm and a pre-registered CUDA protocol.",
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": output["status"], "arms": list(results), "out": str(args.out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
