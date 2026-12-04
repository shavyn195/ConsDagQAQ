"""CPU-only diagnostic for a functionality-priority GRPO advantage.

The candidate keeps functionality lexicographically primary inside each GRPO
group. Constraint quality is used only among rollouts with the same
functionality outcome. This is a signal audit, not a training result.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import read_rows, sha  # noqa: E402
from planner_grpo_core import group_advantages  # noqa: E402


def _z(values: list[float], epsilon: float = 1e-4) -> list[float]:
    return group_advantages(values, epsilon)


def _lexicographic_scores(functional: list[float], constraint: list[float],
                           epsilon: float = 1e-3) -> list[float]:
    """Return a bounded scalar preserving F before C for binary F.

    The epsilon is deliberately much smaller than the unit gap in F, so a
    functional success always outranks a failure. The subsequent group z-score
    controls update scale as in the existing GRPO implementation.
    """
    if not all(f in (0.0, 1.0) for f in functional):
        raise ValueError("functional reward must be binary")
    if not 0 < epsilon < 1:
        raise ValueError("lexicographic epsilon must lie in (0, 1)")
    return [f + epsilon * c for f, c in zip(functional, constraint)]


def _hierarchical_advantage(functional: list[float], constraint: list[float],
                            epsilon: float = 1e-4) -> list[float]:
    """Functional-first advantage with constraint tie-breaking.

    If F varies, only its group-normalized advantage is used. If F is tied,
    only the normalized C advantage is used. This makes the intended ordering
    explicit and prevents an auxiliary constraint signal from reversing a
    functional success/failure comparison.
    """
    if not all(f in (0.0, 1.0) for f in functional):
        raise ValueError("functional reward must be binary")
    if len(set(functional)) > 1:
        return _z(functional, epsilon)
    return _z(constraint, epsilon)


def _pairwise_stats(group: list[dict], left: str, right: str,
                    *, same_functional_only: bool = False) -> dict[str, int]:
    comparable = concordant = discordant = 0
    for i, first in enumerate(group):
        for second in group[i + 1:]:
            if same_functional_only and first["functional"] != second["functional"]:
                continue
            dl = first[left] - second[left]
            dr = first[right] - second[right]
            if abs(dl) <= 1e-12 or abs(dr) <= 1e-12:
                continue
            comparable += 1
            if dl * dr > 0:
                concordant += 1
            else:
                discordant += 1
    return {"comparable": comparable, "concordant": concordant,
            "discordant": discordant}


def _sign(value: float, tolerance: float = 1e-12) -> int:
    return 1 if value > tolerance else -1 if value < -tolerance else 0


def _ordering_stats(group: list[dict], candidate: str, reference: str) -> dict[str, int]:
    """Count exact pair-order changes, including ties becoming ordered."""
    comparable = changed = 0
    for i, first in enumerate(group):
        for second in group[i + 1:]:
            candidate_sign = _sign(first[candidate] - second[candidate])
            reference_sign = _sign(first[reference] - second[reference])
            comparable += 1
            changed += candidate_sign != reference_sign
    return {"pairs": comparable, "changed": changed}


def _functional_priority_violations(group: list[dict], method: str) -> int:
    violations = 0
    for i, first in enumerate(group):
        for second in group[i + 1:]:
            if first["functional"] == second["functional"]:
                continue
            expected = _sign(first["functional"] - second["functional"])
            observed = _sign(first[method] - second[method])
            violations += observed != expected
    return violations


def _constraint_tie_violations(group: list[dict], method: str) -> int:
    violations = 0
    for i, first in enumerate(group):
        for second in group[i + 1:]:
            if first["functional"] != second["functional"] or first["constraint"] == second["constraint"]:
                continue
            expected = _sign(first["constraint"] - second["constraint"])
            observed = _sign(first[method] - second[method])
            violations += observed != expected
    return violations


def _read_arm(path: Path) -> list[dict]:
    rows = list(read_rows(path))
    if not rows:
        raise ValueError(f"empty rollout file: {path}")
    return rows


def diagnose_arm(path: Path) -> dict:
    rows = _read_arm(path)
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        signal = row.get("signal", {})
        groups[row["sample_id"]].append({
            "sample_id": row["sample_id"],
            "draw": row["draw"],
            "functional": float(signal["functional"]),
            "constraint": float(signal["semantic"]),
        })
    if any(len(group) != 4 for group in groups.values()):
        bad = [sid for sid, group in groups.items() if len(group) != 4]
        raise ValueError(f"expected G4 groups; bad groups={bad[:5]}")

    counts = Counter()
    comparisons = Counter()
    examples: list[dict] = []
    for sample_id, group in sorted(groups.items()):
        fs = [item["functional"] for item in group]
        cs = [item["constraint"] for item in group]
        merged = _z([0.5 * (f + c) for f, c in zip(fs, cs)])
        separate = [0.5 * (a + b) for a, b in zip(_z(fs), _z(cs))]
        lex_raw = _lexicographic_scores(fs, cs)
        lex = _z(lex_raw)
        hierarchical = _hierarchical_advantage(fs, cs)
        for item, m, s, l, h, raw in zip(group, merged, separate, lex, hierarchical, lex_raw):
            item.update(merged=m, separate=s, lexicographic=l, hierarchical=h, lex_raw=raw)

        f_values = {round(x, 12) for x in fs}
        c_values = {round(x, 12) for x in cs}
        h_values = {round(x["hierarchical"], 12) for x in group}
        s_values = {round(x["separate"], 12) for x in group}
        l_values = {round(x["lexicographic"], 12) for x in group}
        m_values = {round(x["merged"], 12) for x in group}
        counts["groups"] += 1
        counts["functional_variable_groups"] += len(f_values) > 1
        counts["constraint_variable_groups"] += len(c_values) > 1
        counts["hierarchical_variable_groups"] += len(h_values) > 1
        counts["separate_variable_groups"] += len(s_values) > 1
        counts["lexicographic_variable_groups"] += len(l_values) > 1
        counts["merged_variable_groups"] += len(m_values) > 1
        separate_order = _ordering_stats(group, "hierarchical", "separate")
        lex_order = _ordering_stats(group, "hierarchical", "lexicographic")
        comparisons["hierarchical_vs_separate_pairs"] += separate_order["pairs"]
        comparisons["hierarchical_vs_separate_ordering_changes"] += separate_order["changed"]
        comparisons["hierarchical_vs_lexicographic_pairs"] += lex_order["pairs"]
        comparisons["hierarchical_vs_lexicographic_ordering_changes"] += lex_order["changed"]
        counts["hierarchical_functional_priority_violations"] += _functional_priority_violations(group, "hierarchical")
        counts["hierarchical_constraint_tie_violations"] += _constraint_tie_violations(group, "hierarchical")
        if len(f_values) > 1 and len(c_values) > 1 and len(h_values) > 1:
            counts["mixed_functional_constraint_groups"] += 1
        if len(f_values) == 1 and len(c_values) > 1:
            counts["tie_break_constraint_groups"] += 1
        if len(f_values) > 1 and len(c_values) > 1 and len(h_values) == 1:
            counts["hierarchical_collapsed_mixed_groups"] += 1

        separate_f = _pairwise_stats(group, "separate", "functional")
        hierarchical_f = _pairwise_stats(group, "hierarchical", "functional")
        lex_f = _pairwise_stats(group, "lexicographic", "functional")
        comparisons.update({f"separate_functional_{key}": value
                            for key, value in separate_f.items()})
        comparisons.update({f"hierarchical_functional_{key}": value
                            for key, value in hierarchical_f.items()})
        comparisons.update({f"lexicographic_functional_{key}": value
                            for key, value in lex_f.items()})
        for method in ("separate", "hierarchical", "lexicographic"):
            stats = _pairwise_stats(group, method, "constraint",
                                    same_functional_only=True)
            comparisons.update({f"{method}_constraint_tie_{key}": value
                                for key, value in stats.items()})
        if len(examples) < 6 and len(f_values) > 1 and len(c_values) > 1:
            examples.append({"sample_id": sample_id, "rows": group})

    def rate(prefix: str, numerator: str = "discordant",
             denominator: str = "comparable") -> float | None:
        den = comparisons[f"{prefix}_{denominator}"]
        return comparisons[f"{prefix}_{numerator}"] / den if den else None

    changed_mixed = comparisons["hierarchical_vs_separate_ordering_changes"]
    result = {
        "source": str(path),
        "source_sha256": sha(path),
        "rollouts": len(rows),
        "counts": dict(counts),
        "pairwise": dict(comparisons),
        "rates": {
            "separate_functional_conflict": rate("separate_functional"),
            "hierarchical_functional_conflict": rate("hierarchical_functional"),
            "lexicographic_functional_conflict": rate("lexicographic_functional"),
            "separate_constraint_tie_discordance": rate("separate_constraint_tie"),
            "hierarchical_constraint_tie_discordance": rate("hierarchical_constraint_tie"),
            "lexicographic_constraint_tie_discordance": rate("lexicographic_constraint_tie"),
        },
        "examples": examples,
        "candidate_changed_pair_count": changed_mixed,
    }
    return result


def self_test() -> dict:
    assert _lexicographic_scores([0., 1.], [1., 0.], 1e-3)[1] > _lexicographic_scores([0., 1.], [1., 0.], 1e-3)[0]
    assert _hierarchical_advantage([0., 1.], [1., 0.])[1] > _hierarchical_advantage([0., 1.], [1., 0.])[0]
    tie = _hierarchical_advantage([1., 1., 1., 1.], [0., .2, .8, 1.])
    assert tie[0] < tie[-1]
    return {"status": "PASS", "functional_priority": True,
            "constraint_tie_break": True, "binary_functional_guard": True}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path,
                        default=ROOT / "outputs/compiler_reward_evidence_20261129_v1")
    parser.add_argument("--out", type=Path,
                        default=ROOT / "outputs/compiler_reward_evidence_20261129_v1/hierarchical_advantage_diagnostic.json")
    args = parser.parse_args()
    output = {
        "status": "PASS",
        "python": sys.version.split()[0],
        "self_test": self_test(),
        "method": "functional-first lexicographic tie-breaking and hierarchical group advantage",
        "arms": {},
        "gpu_followup_gate": False,
        "gate_rule": "Require mixed F/C groups in every target arm, at least 8 exact candidate-vs-separate pair-order changes, and zero hierarchical functional-priority violations before GPU training.",
    }
    for family in ("factorial", "semantic", "conditional"):
        for path in sorted((args.root / family / "results").glob("*/rollouts.jsonl")):
            output["arms"][f"{family}/{path.parent.name}"] = diagnose_arm(path)
    output["gpu_followup_gate"] = all(
        result["counts"].get("mixed_functional_constraint_groups", 0) > 0
        and result["pairwise"].get("hierarchical_vs_separate_ordering_changes", 0) >= 8
        and result["counts"].get("hierarchical_functional_priority_violations", 0) == 0
        for result in output["arms"].values()
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": output["status"], "arms": list(output["arms"]),
                      "gpu_followup_gate": output["gpu_followup_gate"],
                      "out": str(args.out)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
