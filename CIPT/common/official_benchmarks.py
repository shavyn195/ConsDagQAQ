"""Thin adapters around released scorers; never substitute a local heuristic."""
from __future__ import annotations

import copy
from functools import lru_cache
import importlib.util
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
RTT = ROOT / "data/raw/benchmarks/rtt/Benchmark"


@lru_cache(maxsize=None)
def load_module(path: str, extra_paths: tuple[str, ...] = (), isolate: tuple[str, ...] = ()):
    source = Path(path).resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Official scorer unavailable: {source}; run prepare_benchmarks.py first")
    old_path = sys.path[:]
    affected = lambda name: any(name == p or name.startswith(p + ".") for p in isolate)
    saved = {k: v for k, v in list(sys.modules.items()) if affected(k)}
    for k in saved:
        del sys.modules[k]
    name = "_official_" + source.parent.name + "_" + source.stem
    spec = importlib.util.spec_from_file_location(name, source)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    try:
        sys.path[:0] = [str(source.parent), *extra_paths]
        spec.loader.exec_module(mod)
    finally:
        sys.path[:] = old_path
        for k in list(sys.modules):
            if affected(k):
                del sys.modules[k]
        sys.modules.update(saved)
    return mod


def instruction_score(example: dict, response: str, benchmark: str) -> dict:
    import nltk
    local_nltk = str(ROOT / "third_party/nltk_data")
    if local_nltk not in nltk.data.path:
        nltk.data.path.insert(0, local_nltk)
    if benchmark == "ifeval":
        lib = load_module(str(ROOT / "third_party/IFEval/instruction_following_eval/evaluation_lib.py"),
                          (str(ROOT / "third_party/IFEval"),))
    elif benchmark == "ifbench":
        lib = load_module(str(RTT / "IFBench/evaluation_lib.py"), (),
                          ("instructions", "instructions_util", "instructions_registry"))
    else:
        raise ValueError(benchmark)
    inp = lib.InputExample(key=example["key"], prompt=example["prompt"],
                           instruction_id_list=copy.deepcopy(example["instruction_id_list"]), kwargs=copy.deepcopy(example["kwargs"]))
    result = lib.test_instruction_following_strict(inp, {inp.prompt: response})
    return {"pass_all": int(result.follow_all_instructions), "n_instr": len(result.follow_instruction_list),
            "n_pass": sum(result.follow_instruction_list)}


def muldimif_module():
    base = ROOT / "third_party/cc_opd/benchmarks/MulDimIF/Code"
    return load_module(str(base / "evaluation/evaluation.py"), (str(base),), ("scripts", "utils"))


def table_score(ground_truth: dict, response: str) -> dict:
    """Use the same official constraint classes as MulDimIF / HIR tables."""
    module = muldimif_module()
    if not ground_truth.get("constraints"):
        raise ValueError("No table constraints")
    # Instantiate/resolve even for an empty answer: unsupported labels must fail loudly.
    checkers = [(module.get_instance(f"{c[0]}_{c[1]}"), c[-1]) for c in ground_truth["constraints"]]
    results = [bool(response.strip()) and bool(checker.check(rule, response)) for checker, rule in checkers]
    return {"pass_all": int(all(results)), "n_instr": len(results), "n_pass": sum(results)}


def naturalplan_score(example: dict, response: str) -> dict:
    lib = load_module(str(ROOT / "data/raw/benchmarks/natural-plan/evaluate_meeting_planning.py"))
    start, time = example["constraints"][0]
    constraints = lib.process_constraints(example["constraints"][1:])
    # The released validator prints invalid-step diagnostics; retain these in logs.
    score = lib.validator_from_text(lib.parse_text_plan(response), constraints, start, time, example["dist_matrix"])
    gold = lib.validator_from_text(example["golden_plan"], constraints, start, time, example["dist_matrix"])
    return {"pass_all": int(score == gold), "valid_meetings": score, "optimal_meetings": gold}


def score_samples(rows: list[dict], responses: list[dict], n_samples: int = 3) -> dict:
    """Average independent sample-pass rates; missing outputs remain failures."""
    if not rows or n_samples < 1:
        raise ValueError("Nonempty benchmark and positive n_samples required")
    if len({r["id"] for r in rows}) != len(rows) or len({r["benchmark"] for r in rows}) != 1:
        raise ValueError("Rows must have unique IDs and one benchmark")
    expected = {(r["id"], i) for r in rows for i in range(n_samples)}
    supplied = {}
    for r in responses:
        key = (r["id"], r["sample"])
        if key not in expected or key in supplied:
            raise ValueError(f"Unexpected/duplicate response identity: {key}")
        if not isinstance(r.get("response"), str):
            raise ValueError(f"Response must be a string: {key}")
        supplied[key] = r["response"]
    scored = []
    for row in rows:
        for sample in range(n_samples):
            key = (row["id"], sample)
            text = supplied.get(key, "").rsplit("</think>", 1)[-1].strip()
            name = row["benchmark"]
            if key not in supplied:
                result = {"pass_all": 0}
            elif name in ("ifeval", "ifbench"):
                result = instruction_score(row["source"], text, name)
            elif name == "muldimif":
                result = table_score(row["source"], text)
            elif name == "naturalplan":
                result = naturalplan_score(row["source"], text)
            else:
                raise ValueError(f"No official scorer connected for {name}")
            scored.append({"id": row["id"], "sample": sample, "difficulty": row["source"].get("difficulty"),
                           "missing": key not in supplied, **result})
    per_sample = []
    for sample in range(n_samples):
        group = [r for r in scored if r["sample"] == sample]
        if rows and rows[0]["benchmark"] == "muldimif":
            levels = sorted({r["difficulty"] for r in group})
            accuracy = sum(sum(r["pass_all"] for r in group if r["difficulty"] == l) /
                           sum(r["difficulty"] == l for r in group) for l in levels) / max(1, len(levels))
        else:
            accuracy = sum(r["pass_all"] for r in group) / max(1, len(group))
        per_sample.append(accuracy)
    return {"n_prompts": len(rows), "n_samples": n_samples, "n_expected_outputs": len(expected),
            "n_missing": len(expected) - len(supplied), "sample_accuracy": per_sample,
            "accuracy": sum(per_sample) / max(1, n_samples), "rows": scored}
