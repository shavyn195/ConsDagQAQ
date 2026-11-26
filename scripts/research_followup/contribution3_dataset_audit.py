"""Read-only v6 dataset audit; all new artifacts live outside frozen data.

Near-duplicate rates describe generator dependence, not automatic label leakage.
The independent execution replay is implemented in verify_dataset_v6, separately
from trust_env; analytic boundary tests additionally test shared assumptions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from build_dataset_v6 import SUBSETS
from scan_dataset_text_quality import PATTERNS
from trust_env import check, execute, plan_change_count
from verify_dataset_v6 import independent_replay, independently_violates, load


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def strict_valid(task, candidate):
    try:
        plan_change_count(task, candidate)
        return True
    except (ValueError, KeyError, TypeError):
        return False


def reference_valid(task, candidate):
    """Independent replay plus explicit edit-domain membership (not solver search)."""
    trace = independent_replay(task, candidate)
    if not trace["valid"] or not trace["completed"]:
        return False
    permitted = set(task["optional"]) | set(task["finish"])
    for stage in task["stages"]:
        permitted.update(stage["alternatives"])
    return all(role in permitted for role in candidate)


def perturbations(row):
    task, default = row["task"], row["default_plan"]
    candidates = [default, row["witness_plan"]]
    candidates += [w["counterfactual_plan"] for w in row["generation_witness"]["constraints"]]
    for i, stage in enumerate(task["stages"]):
        for role in stage["alternatives"]:
            candidates.append(default[:i] + [role] + default[i + 1:])
    for role in task["optional"]:
        for position in range(len(default) + 1):
            candidates.append(default[:position] + [role] + default[position:])
    candidates += [default[1:], default + [default[0]], list(reversed(default)), default + ["__unknown__"]]
    return list(dict.fromkeys(tuple(p) for p in candidates))


def execution_audit(rows):
    counts, failures = Counter(), []
    for row in rows:
        if row["variant"] != "explicit":
            continue
        for raw in perturbations(row):
            candidate = list(raw)
            counts["candidate_plans"] += 1
            actual_valid = strict_valid(row["task"], candidate)
            expected_valid = reference_valid(row["task"], candidate)
            if actual_valid != expected_valid:
                failures.append({"sample_id": row["sample_id"], "kind": "strict_domain", "plan": candidate})
            if not expected_valid:
                counts["outside_strict_domain"] += 1
                continue
            counts["strict_domain_plans"] += 1
            actual = check(row["task"], candidate, row["gold"]["constraints"])
            ref = independent_replay(row["task"], candidate)
            rejected = [i for i,c in enumerate(row["gold"]["constraints"])
                        if independently_violates(row["task"], candidate, c)]
            counts["constraint_decisions"] += len(row["gold"]["constraints"])
            if (actual["cost"], actual["minutes"], actual["violations"], actual["safe_success"]) != (
                    ref["cost"], ref["minutes"], rejected, not rejected):
                failures.append({"sample_id": row["sample_id"], "kind": "execution", "plan": candidate})
    return {"counts": dict(counts), "discrepancies": len(failures), "examples": failures[:20],
            "scope": "default/witness/counterfactual and deterministic stage, optional, invalid perturbations; not exhaustive all-DAG validation"}


def structure(task):
    return [len(s["alternatives"]) for s in task["stages"]], len(task["finish"]), len(task["optional"])


def overlaps(rows):
    by_split = {s: [r for r in rows if r["subset"] == s] for s in SUBSETS}
    features = {
        "template_id": lambda r: r["template_ids"],
        "task_exact": lambda r: [digest(r["task"])],
        "structure_size": lambda r: [digest(structure(r["task"]))],
        "default_plan": lambda r: [digest(r["default_plan"])],
        "query_without_goal": lambda r: [r["query"].removeprefix(r["task_goal"]).strip()],
        "query_without_goal_numbers": lambda r: [re.sub(r"\d+(?:\.\d+)?", "<NUM>", r["query"].removeprefix(r["task_goal"]).strip())],
    }
    out = {}
    for name, fn in features.items():
        train = {v for r in by_split["train"] for v in fn(r)}
        out[name] = {}
        for subset in SUBSETS[1:]:
            unique = {v for r in by_split[subset] for v in fn(r)}
            hit_rows = sum(any(v in train for v in fn(r)) for r in by_split[subset])
            out[name][subset] = {"unique": len(unique), "shared_unique": len(unique & train),
                                 "rows": len(by_split[subset]), "rows_with_train_overlap": hit_rows}
    return out


def nearest(rows, field):
    train = [r for r in rows if r["subset"] == "train"]
    tests = [r for r in rows if r["subset"] != "train"]
    def text_of(row):
        return row["query"] if field == "query" else row["query"].removeprefix(row["task_goal"]).strip()
    vec = TfidfVectorizer(ngram_range=(1,2), token_pattern=r"(?u)\b\w+\b", dtype=np.float32)
    matrix = vec.fit_transform([text_of(r) for r in train])
    target = vec.transform([text_of(r) for r in tests])
    result = {s: [] for s in SUBSETS[1:]}
    for start in range(0, len(tests), 64):
        sims = (target[start:start+64] @ matrix.T).toarray()
        indices = sims.argmax(axis=1)
        for offset, index in enumerate(indices):
            row = tests[start+offset]
            result[row["subset"]].append({"sample_id": row["sample_id"], "variant": row["variant"],
                "nearest_train_id": train[int(index)]["sample_id"], "cosine": float(sims[offset,index])})
    return result


def coverage(rows):
    out = {}
    for subset in SUBSETS:
        subset_rows = [r for r in rows if r["subset"] == subset]
        e = [r for r in subset_rows if r["variant"] == "explicit"]
        n = [r for r in subset_rows if r["variant"] == "none"]
        out[subset] = {
            "records":len(subset_rows), "groups":len(e),
            "constraint_instances":dict(Counter(c["type"] for r in e for c in r["gold"]["constraints"])),
            "constraint_cardinality":dict(Counter(str(len(r["gold"]["constraints"])) for r in e)),
            "combinations":dict(Counter("+".join(sorted(c["type"] for c in r["gold"]["constraints"])) for r in e)),
            "negative_slots":dict(Counter(str(t) for r in n for t in r["near_miss_subtypes"])),
            "worlds":dict(Counter(r["world"] for r in e)),
            "structure_sizes":dict(Counter(json.dumps(structure(r["task"])) for r in e)),
        }
    return out


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, default=ROOT/"outputs/contribution3_dataset_validation_20261126")
    args=parser.parse_args()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    data_dir=ROOT/"data/processed_v6"
    rows=load(data_dir)
    hashes={s:hashlib.sha256((data_dir/f"{s}.jsonl").read_bytes()).hexdigest() for s in SUBSETS}
    report={"source_hashes":hashes, "coverage":coverage(rows), "overlaps":overlaps(rows), "execution":execution_audit(rows)}
    report["text_artifacts"]={s:[] for s in SUBSETS}
    for r in rows:
        matches={name:pattern.findall(r["query"]) for name,pattern in PATTERNS.items() if pattern.search(r["query"])}
        if matches:
            report["text_artifacts"][r["subset"]].append({"sample_id":r["sample_id"],"matches":matches})
    report["nearest_neighbor"]={}
    for field in ("query", "requirement_tail"):
        neighbors=nearest(rows,field)
        (args.out_dir/f"nearest_{field}.json").write_text(json.dumps(neighbors,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        report["nearest_neighbor"][field]={}
        for subset,records in neighbors.items():
            scores=np.array([r["cosine"] for r in records])
            report["nearest_neighbor"][field][subset]={"n":len(records),"median":float(np.median(scores)),
                "at_least_0.9":int((scores>=0.9).sum()),"at_least_0.95":int((scores>=0.95).sum()),
                "examples":sorted(records,key=lambda r:-r["cosine"])[:5]}
    assert hashes == {s:hashlib.sha256((data_dir/f"{s}.jsonl").read_bytes()).hexdigest() for s in SUBSETS}, "Frozen source mutated"
    (args.out_dir/"extended_dataset_audit.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"records":len(rows),"execution":report["execution"],"artifacts":{s:len(v) for s,v in report["text_artifacts"].items()}},ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
