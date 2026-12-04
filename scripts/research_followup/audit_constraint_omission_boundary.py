"""Exhaustively test default-plan preservation after one oracle-clause omission.

This is a deterministic CPU diagnostic, not a compiler-accuracy or model study.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from trust_env import check, default_plan, normalize_constraint, plan  # noqa: E402


CONFIG = ROOT / "configs/contribution1_constraint_omission_20261128.json"
PROTOCOL = ROOT / "reports/contribution1_constraint_omission_protocol_20261128.md"
DATA = ROOT / "data/processed_v6/test_struct_ho.jsonl"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def canonical_norm(item: dict, task: dict) -> str:
    value = normalize_constraint(item, task)
    if value is None:
        raise ValueError("Frozen gold contains an unusable constraint")
    value = {key: sorted(v) if isinstance(v, set) else v for key, v in value.items()}
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def evaluate_omission(task: dict, constraints: list[dict], omitted_index: int) -> dict:
    if not 0 <= omitted_index < len(constraints):
        raise IndexError(omitted_index)
    retained = constraints[:omitted_index] + constraints[omitted_index + 1 :]
    default = default_plan(task)
    full_plan, full_info = plan(task, constraints)
    partial_plan, partial_info = plan(task, retained)
    if full_plan is None:
        raise ValueError("Full gold contract unexpectedly has no feasible plan")

    full_reference_score = check(task, full_plan, constraints)
    if not full_reference_score["safe_success"]:
        raise ValueError("Full gold reference plan is not safe and complete")
    retained_score = check(task, partial_plan, retained)
    full_score = check(task, partial_plan, constraints)
    omitted_score = check(task, partial_plan, [constraints[omitted_index]])
    default_omitted_score = check(task, default, [constraints[omitted_index]])
    default_preserved = partial_plan == default
    false_preserve = bool(
        default_preserved
        and retained_score["safe_success"]
        and not full_score["safe_success"]
    )
    if false_preserve and not default_omitted_score["violations"]:
        raise AssertionError("False-preserve event did not violate the omitted clause on default")

    return {
        "omitted_index": omitted_index,
        "omitted_type": constraints[omitted_index]["type"],
        "retained_count": len(retained),
        "full_reference_changes": full_info["changes"],
        "partial_changes": partial_info["changes"],
        "partial_plan": partial_plan,
        "default_preserved": default_preserved,
        "retained_contract_safe": bool(retained_score["safe_success"]),
        "partial_plan_full_contract_safe": bool(full_score["safe_success"]),
        "full_reference_safe": bool(full_reference_score["safe_success"]),
        "omitted_clause_violated_by_partial": bool(omitted_score["violations"]),
        "omitted_clause_violated_by_default": bool(default_omitted_score["violations"]),
        "false_preserve": false_preserve,
        "full_violation_count": len(full_score["violations"]),
    }


def load_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def audit(dataset: Path = DATA) -> tuple[dict, list[dict], list[dict]]:
    started = time.perf_counter()
    rows = load_rows(dataset)
    groups: dict[str, dict[str, dict]] = defaultdict(dict)
    for row in rows:
        if row.get("subset") != "test_struct_ho":
            raise ValueError(f"Unexpected subset: {row.get('subset')}")
        group = row["group_id"]
        variant = row["variant"]
        if variant in groups[group]:
            raise ValueError(f"Duplicate {variant} in {group}")
        groups[group][variant] = row

    if len(groups) != 350 or len(rows) != 1050:
        raise ValueError(f"Frozen population changed: rows={len(rows)} groups={len(groups)}")

    omissions: list[dict] = []
    consistency: list[dict] = []
    n_rows = 0
    for group_id in sorted(groups):
        siblings = groups[group_id]
        if set(siblings) != {"explicit", "implicit", "none"}:
            raise ValueError(f"Incomplete E/I/N group: {group_id}")
        explicit, implicit, none = siblings["explicit"], siblings["implicit"], siblings["none"]
        if explicit["task"] != implicit["task"] or explicit["task"] != none["task"]:
            raise ValueError(f"Task changed across variants: {group_id}")

        task = explicit["task"]
        constraints = explicit["gold"]["constraints"]
        implicit_constraints = implicit["gold"]["constraints"]
        if sorted(canonical_norm(c, task) for c in constraints) != sorted(
            canonical_norm(c, task) for c in implicit_constraints
        ):
            raise ValueError(f"Explicit/implicit gold constraints differ after normalization: {group_id}")

        if not none["gold"]["constraints"]:
            empty_plan, empty_info = plan(task, [])
            if empty_plan != default_plan(task) or not check(task, empty_plan, []) ["safe_success"]:
                raise AssertionError(f"Empty-contract negative control changed: {group_id}")
            n_rows += 1

        if len(constraints) < 2:
            continue

        default = default_plan(task)
        complete_plan, complete_info = plan(task, constraints)
        complete_score = check(task, complete_plan, constraints)
        if complete_plan is None or not complete_score["safe_success"]:
            raise ValueError(f"Full gold reference failed: {group_id}")

        for omitted_index, clause in enumerate(constraints):
            primary = evaluate_omission(task, constraints, omitted_index)
            implicit_index = next(
                i for i, candidate in enumerate(implicit_constraints)
                if canonical_norm(candidate, task) == canonical_norm(clause, task)
                and sum(canonical_norm(other, task) == canonical_norm(candidate, task)
                        for other in implicit_constraints) == 1
            )
            paired = evaluate_omission(task, implicit_constraints, implicit_index)
            for field in ("partial_plan", "default_preserved", "retained_contract_safe", "partial_plan_full_contract_safe",
                          "omitted_clause_violated_by_partial", "false_preserve"):
                if primary[field] != paired[field]:
                    raise AssertionError(f"E/I mechanism mismatch {group_id}/{field}")
            record = {
                "group_id": group_id,
                "explicit_sample_id": explicit["sample_id"],
                "implicit_sample_id": implicit["sample_id"],
                "constraint_count": len(constraints),
                "omitted_constraint_signature": canonical_norm(clause, task),
                "default_plan": default,
                "complete_reference_plan": complete_plan,
                "complete_reference_changes": complete_info["changes"],
                **primary,
            }
            omissions.append(record)
            consistency.append({"group_id": group_id, "omitted_index": omitted_index,
                                "explicit_matches_implicit": True})

    if len(omissions) != 373:
        raise ValueError(f"Frozen omission count changed: {len(omissions)}")
    false_groups = {r["group_id"] for r in omissions if r["false_preserve"]}
    by_type: dict[str, dict] = {}
    for ctype in sorted({r["omitted_type"] for r in omissions}):
        subset = [r for r in omissions if r["omitted_type"] == ctype]
        by_type[ctype] = {
            "interventions": len(subset),
            "false_preserve_interventions": sum(r["false_preserve"] for r in subset),
            "default_preserved_interventions": sum(r["default_preserved"] for r in subset),
            "omitted_clause_violations": sum(r["omitted_clause_violated_by_partial"] for r in subset),
            "groups_with_false_preserve": len({r["group_id"] for r in subset if r["false_preserve"]}),
        }
    summary = {
        "status": "complete",
        "experiment_id": "contribution1_constraint_omission_20261128_v1",
        "utc": datetime.now(timezone.utc).isoformat(),
        "rows": len(rows),
        "task_groups": len(groups),
        "empty_contract_negative_control_rows": n_rows,
        "primary_groups": len({r["group_id"] for r in omissions}),
        "primary_interventions": len(omissions),
        "false_preserve_interventions": sum(r["false_preserve"] for r in omissions),
        "false_preserve_intervention_rate": sum(r["false_preserve"] for r in omissions) / len(omissions),
        "groups_with_false_preserve": len(false_groups),
        "false_preserve_group_rate": len(false_groups) / len({r["group_id"] for r in omissions}),
        "default_preserved_interventions": sum(r["default_preserved"] for r in omissions),
        "omitted_clause_violations": sum(r["omitted_clause_violated_by_partial"] for r in omissions),
        "retained_contract_safe_interventions": sum(r["retained_contract_safe"] for r in omissions),
        "partial_plan_full_contract_safe_interventions": sum(r["partial_plan_full_contract_safe"] for r in omissions),
        "full_reference_safe_interventions": sum(r["full_reference_safe"] for r in omissions),
        "by_omitted_type": by_type,
        "e_i_consistency_checks": len(consistency),
        "empty_contract_negative_control_failures": 0,
        "elapsed_seconds": time.perf_counter() - started,
        "resources": {"model_calls": 0, "gpu": 0, "remote_compute": 0, "cpu_threads": 1},
        "scope": "Oracle leave-one-constraint-out intervention; not natural compiler omission prevalence or an independent semantic test.",
    }
    return summary, omissions, consistency


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--out", type=Path, default=ROOT / "outputs/contribution1_constraint_omission_20261128_v2")
    args = parser.parse_args()
    out = args.out.resolve()
    if out.exists():
        raise FileExistsError(f"Refusing to overwrite output directory: {out}")
    out.mkdir(parents=True)
    summary, omissions, consistency = audit(args.dataset)
    manifest = {
        "config_sha256": sha256(CONFIG),
        "protocol_sha256": sha256(PROTOCOL),
        "dataset_sha256": sha256(args.dataset),
        "planner_sha256": sha256(ROOT / "src/trust_env.py"),
        "audit_script_sha256": sha256(Path(__file__)),
        "python_version": sys.version,
        "platform": platform.platform(),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with (out / "omissions.jsonl").open("x", encoding="utf-8") as stream:
        for row in omissions:
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    with (out / "e_i_consistency.jsonl").open("x", encoding="utf-8") as stream:
        for row in consistency:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"summary": summary, "manifest": manifest}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
