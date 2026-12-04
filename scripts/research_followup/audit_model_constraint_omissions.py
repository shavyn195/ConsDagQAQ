"""Audit actual saved v6 model outputs for usable partial contracts and unsafe default preservation."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts" / "research_followup"))

from common import align, read_rows, sha
from run_e1 import core_key, strict_parse
from trust_env import check, default_plan, normalize_constraint, plan

CONFIG = ROOT / "configs/contribution1_model_omission_20261128.json"
PROTOCOL = ROOT / "reports/contribution1_model_omission_protocol_20261128.md"
OUT = ROOT / "outputs/contribution1_model_omission_20261128_v1"


def compare_clause_cores(gold: list[dict], predicted: list[dict]) -> dict:
    """Return multiset matches; exact core means type+params, as in run_e1 scoring."""
    gold_counts = Counter(core_key(c) for c in gold)
    predicted_counts = Counter(core_key(c) for c in predicted)
    matched = gold_counts & predicted_counts
    missing = gold_counts - matched
    extra = predicted_counts - matched
    missing_types: Counter[str] = Counter()
    for clause in gold:
        key = core_key(clause)
        if missing[key] > 0:
            missing_types[str(clause.get("type", "<missing>"))] += 1
            missing[key] -= 1
    return {
        "gold_clause_count": sum(gold_counts.values()),
        "predicted_clause_count": sum(predicted_counts.values()),
        "matched_clause_count": sum(matched.values()),
        "missing_gold_clause_count": sum(gold_counts.values()) - sum(matched.values()),
        "extra_predicted_clause_count": sum(extra.values()),
        "strict_core_subset": bool(predicted) and not extra and sum(matched.values()) == sum(predicted_counts.values()),
        "missing_gold_types": dict(sorted(missing_types.items())),
    }


def is_false_preserve(*, valid_incomplete: bool, default_preserved: bool,
                      completed: bool, partial_safe: bool, full_gold_violated: bool) -> bool:
    return bool(valid_incomplete and default_preserved and completed and partial_safe and full_gold_violated)


def audit_record(row: dict, prediction_row: dict, seed: str) -> dict:
    parsed = strict_parse(prediction_row["raw"])
    gold = row["gold"]["constraints"]
    predicted = parsed["constraints"] if parsed is not None else []
    comparison = compare_clause_cores(gold, predicted)
    all_usable = parsed is not None and all(normalize_constraint(c, row["task"]) is not None for c in predicted)
    valid_incomplete = bool(
        all_usable
        and comparison["strict_core_subset"]
        and comparison["predicted_clause_count"] < comparison["gold_clause_count"]
    )

    candidate = None
    planner_info = {"usable_constraints": 0, "unusable_constraints": 0}
    partial_check = None
    full_check = None
    default_preserved = False
    if parsed is not None:
        candidate, planner_info = plan(row["task"], predicted)
        default_preserved = candidate == default_plan(row["task"])
        if all_usable:
            partial_check = check(row["task"], candidate, predicted)
        if candidate is not None:
            full_check = check(row["task"], candidate, gold)

    completed = bool(full_check and full_check["completed"])
    partial_safe = bool(partial_check and partial_check["safe_success"])
    full_gold_violated = bool(full_check and full_check["completed"] and full_check["violations"])
    false_preserve = is_false_preserve(
        valid_incomplete=valid_incomplete,
        default_preserved=default_preserved,
        completed=completed,
        partial_safe=partial_safe,
        full_gold_violated=full_gold_violated,
    )
    return {
        "seed": seed,
        "sample_id": row["sample_id"],
        "group_id": row["group_id"],
        "gold_clause_count": len(gold),
        "parse_valid": parsed is not None,
        "query_state": parsed.get("query_state") if parsed else None,
        "predicted_clause_count": len(predicted),
        "all_predicted_clauses_usable": bool(all_usable),
        **comparison,
        "valid_incomplete_contract": valid_incomplete,
        "planner_usable_constraints": planner_info["usable_constraints"],
        "planner_unusable_constraints": planner_info["unusable_constraints"],
        "planned": candidate is not None,
        "default_preserved": default_preserved,
        "partial_contract_safe": partial_safe if partial_check else None,
        "completed": completed,
        "full_gold_safe": bool(full_check and full_check["safe_success"]),
        "full_gold_violated": full_gold_violated,
        "full_gold_violation_count": len(full_check["violations"]) if full_check else None,
        "false_preserve": false_preserve,
        "raw_sha256": hashlib.sha256(prediction_row["raw"].encode("utf-8")).hexdigest(),
    }


def rate(count: int, total: int) -> float | None:
    return count / total if total else None


def group_bootstrap(records: list[dict], repetitions: int, seed: int) -> dict:
    """Resample groups; keep all three model seeds together within each group."""
    import numpy as np

    by_group: dict[str, list[int]] = defaultdict(list)
    for record in records:
        by_group[record["group_id"]].append(int(record["false_preserve"]))
    groups = sorted(by_group)
    if not groups or any(len(by_group[group]) != 3 for group in groups):
        raise ValueError("Expected exactly three model-seed outcomes per task group")
    values = np.asarray([sum(by_group[group]) / 3 for group in groups], dtype=float)
    rng = np.random.default_rng(seed)
    indices = rng.integers(0, len(values), size=(repetitions, len(values)))
    estimates = values[indices].mean(axis=1)
    lo, hi = np.quantile(estimates, [0.025, 0.975])
    return {
        "groups": len(groups),
        "repetitions": repetitions,
        "seed": seed,
        "rate": float(values.mean()),
        "percentile_95_ci": [float(lo), float(hi)],
        "unit": "group_id, retaining all three model-seed outcomes",
    }


def summarize(records: list[dict], seeds: list[str], expected_groups: int) -> dict:
    grouped = {seed: [r for r in records if r["seed"] == seed] for seed in seeds}
    by_seed = {}
    for seed, rows in grouped.items():
        n = len(rows)
        partial = sum(r["valid_incomplete_contract"] for r in rows)
        preserve = sum(r["false_preserve"] for r in rows)
        by_seed[seed] = {
            "groups": n,
            "strict_parse_valid": sum(r["parse_valid"] for r in rows),
            "all_clauses_usable": sum(r["all_predicted_clauses_usable"] for r in rows),
            "valid_incomplete_contracts": partial,
            "valid_incomplete_rate": rate(partial, n),
            "default_preserved": sum(r["default_preserved"] for r in rows),
            "false_preserve": preserve,
            "false_preserve_rate": rate(preserve, n),
            "partial_plan_safe": sum(r["partial_contract_safe"] is True for r in rows),
            "full_gold_violated_after_partial_plan": sum(r["valid_incomplete_contract"] and r["full_gold_violated"] for r in rows),
        }
    groups_with_event = len({r["group_id"] for r in records if r["false_preserve"]})
    missing_type = Counter()
    false_preserve_type = Counter()
    for r in records:
        if r["valid_incomplete_contract"]:
            missing_type.update(r["missing_gold_types"])
            if r["false_preserve"]:
                false_preserve_type.update(r["missing_gold_types"])
    n = len(records)
    return {
        "status": "complete",
        "population": {
            "model_group_predictions": n,
            "task_groups": len({r["group_id"] for r in records}),
            "expected_task_groups": expected_groups,
            "training_seeds": seeds,
            "unit": "one explicit row per group and saved model seed",
        },
        "all_seeds": {
            "strict_parse_valid": sum(r["parse_valid"] for r in records),
            "valid_incomplete_contracts": sum(r["valid_incomplete_contract"] for r in records),
            "valid_incomplete_rate": rate(sum(r["valid_incomplete_contract"] for r in records), n),
            "default_preserved": sum(r["default_preserved"] for r in records),
            "false_preserve": sum(r["false_preserve"] for r in records),
            "false_preserve_rate": rate(sum(r["false_preserve"] for r in records), n),
            "groups_with_false_preserve": groups_with_event,
            "group_event_rate": rate(groups_with_event, expected_groups),
            "partial_plan_safe": sum(r["partial_contract_safe"] is True for r in records),
            "full_gold_violated_after_partial_plan": sum(r["valid_incomplete_contract"] and r["full_gold_violated"] for r in records),
        },
        "by_seed": by_seed,
        "omitted_gold_clause_counts": {
            "among_valid_incomplete_contracts": dict(sorted(missing_type.items())),
            "among_false_preserve_events": dict(sorted(false_preserve_type.items())),
        },
        "bootstrap": group_bootstrap(records, repetitions=10000, seed=20261128),
        "scope": "Historical saved predictions on a synthetic, previously exposed test split; not natural production prevalence or independent confirmation.",
    }


def main() -> None:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    dataset_path = ROOT / cfg["dataset"]["path"]
    if sha(dataset_path) != cfg["dataset"]["sha256"]:
        raise ValueError("Frozen dataset SHA-256 mismatch")
    all_rows = read_rows(dataset_path)
    by_id = {row["sample_id"]: row for row in all_rows}
    if len(by_id) != len(all_rows):
        raise ValueError("Duplicate dataset sample_id")
    population = [row for row in all_rows if row["variant"] == "explicit" and len(row["gold"]["constraints"]) >= 2]
    groups = {row["group_id"] for row in population}
    if len(population) != cfg["population"]["expected_groups"] or len(groups) != cfg["population"]["expected_groups"]:
        raise ValueError("Frozen primary population size/group count changed")
    distribution = Counter(str(len(row["gold"]["constraints"])) for row in population)
    if dict(sorted(distribution.items())) != cfg["population"]["gold_constraint_distribution"]:
        raise ValueError("Frozen gold-constraint distribution changed")

    seeds = sorted(cfg["model_predictions"], key=int)
    records = []
    input_hashes = {cfg["dataset"]["path"]: sha(dataset_path)}
    for seed in seeds:
        item = cfg["model_predictions"][seed]
        prediction_path = ROOT / item["path"]
        if sha(prediction_path) != item["sha256"]:
            raise ValueError(f"Frozen prediction SHA-256 mismatch for seed {seed}")
        input_hashes[item["path"]] = sha(prediction_path)
        prediction_rows = read_rows(prediction_path)
        if len(prediction_rows) != cfg["population"]["expected_rows_per_seed"]:
            raise ValueError(f"Unexpected prediction count for seed {seed}")
        aligned = align(all_rows, prediction_rows)
        by_prediction = {p["sample_id"]: p for p in aligned}
        for row in population:
            records.append(audit_record(row, by_prediction[row["sample_id"]], seed))

    if len(records) != cfg["population"]["expected_total_model_group_predictions"]:
        raise ValueError("Unexpected model-group record count")
    output = ROOT / "outputs/contribution1_model_omission_20261128_v1"
    output.mkdir(parents=True, exist_ok=False)
    with (output / "records.jsonl").open("x", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
    summary = summarize(records, seeds, cfg["population"]["expected_groups"])
    summary["experiment_id"] = cfg["experiment_id"]
    summary["config_sha256"] = sha(CONFIG)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    sources = [CONFIG, PROTOCOL, Path(__file__), ROOT / "scripts/research_followup/common.py", ROOT / "src/run_e1.py", ROOT / "src/trust_env.py"]
    provenance = {
        "experiment_id": cfg["experiment_id"],
        "input_sha256": input_hashes,
        "source_sha256": {p.relative_to(ROOT).as_posix(): sha(p) for p in sources},
        "output_sha256": {"records.jsonl": sha(output / "records.jsonl"), "summary.json": sha(output / "summary.json")},
        "resources": cfg["compute"],
    }
    (output / "provenance.json").write_text(json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
