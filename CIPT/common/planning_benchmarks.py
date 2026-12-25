"""Released TravelPlanner validation and PlanBench generated Blocksworld adapters."""
import ast
import csv
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TP = ROOT / "data/raw/travelplanner_local/validation.csv"
BW = ROOT / "data/raw/benchmarks/planbench/llm_planning_analysis/instances/blocksworld"
FIELDS = ("current_city", "transportation", "breakfast", "attraction", "lunch", "dinner", "accommodation")


def travel_rows():
    rows = []
    csv.field_size_limit(10_000_000)
    with TP.open(encoding="utf-8-sig", newline="") as f:
        for idx, item in enumerate(csv.DictReader(f), 1):
            refs = ast.literal_eval(item.pop("reference_information"))
            for key in ("days", "people_number", "visiting_city_number", "budget"):
                item[key] = int(item[key])
            for key in ("local_constraint", "date"):
                item[key] = ast.literal_eval(item[key])
            # Retain all released entries. Collapse fixed-width table padding only.
            context = "\n".join(x["Description"] + "\n" + re.sub(r"[ \t]+", " ", x["Content"]) for x in refs)
            prompt = (context + "\n" + item["query"] +
                      "\nReturn only <plan>JSON_ARRAY</plan>. Each day has integer day (1-based) "
                      "and string fields " + ", ".join(FIELDS) + ". Use exact names, 'Name, City' for places, "
                      "semicolon after each attraction, '-' for absent entries. Use 'from A to B' for transit "
                      "current_city and 'Flight Number: F123, from A to B, Departure Time: HH:MM, Arrival Time: HH:MM' "
                      "or 'Self-driving, from A to B, duration: ..., distance: ..., cost: ...' for transportation.")
            rows.append({"id": str(idx), "benchmark": "travelplanner", "prompt": prompt, "source": item})
    if len(rows) != 180:
        raise ValueError("Expected TravelPlanner validation (180)")
    return rows


@lru_cache(maxsize=1)
def travel_scorers():
    from common.official_benchmarks import load_module
    repo = ROOT / "third_party/TravelPlanner"
    old = Path.cwd()
    try:
        # Released tools resolve ../database relative to evaluation/. Load once
        # in the single-threaded score process, then restore cwd and imports.
        os.chdir(repo / "evaluation")
        return tuple(load_module(str(Path.cwd() / (name + "_constraint.py")), (str(repo),),
                                 ("tools", "utils")) for name in ("commonsense", "hard"))
    finally:
        os.chdir(old)


def travel_score(source, text):
    commonsense, hard = travel_scorers()
    try:
        plan = json.loads(re.fullmatch(r"\s*<plan>(.*?)</plan>\s*", text, re.S)[1])
        if not isinstance(plan, list) or not plan or not all(
            isinstance(d, dict) and type(d.get("day")) is int and
            all(isinstance(d.get(k), str) for k in FIELDS) for d in plan):
            raise ValueError
    except (ValueError, TypeError):
        return {"pass_all": 0, "decoded": 0, "plan": []}
    result = {"decoded": 1, "pass_all": 0, "plan": plan}
    if len(plan) != source["days"] or any(d["day"] != i for i, d in enumerate(plan, 1)):
        return {**result, "error": "invalid_days"}
    try:
        cc = commonsense.evaluation(source, plan)
        ok = cc["is_not_absent"][0] and cc["is_valid_information_in_sandbox"][0]
        hc = hard.evaluation(source, plan) if ok else None
    except (IndexError, KeyError, ValueError, AttributeError, TypeError) as exc:
        return {**result, "error": "unscorable_plan:" + type(exc).__name__}
    checks = {k: None if v[0] is None else bool(v[0]) for k, v in {**cc, **(hc or {})}.items()}
    return {**result, "checks": checks, "pass_all": int(bool(hc) and False not in checks.values())}


def block_objects(problem):
    declaration = re.search(r":objects\b([^)]*)", re.sub(r";[^\n]*", "", problem), re.I)
    if not declaration:
        raise ValueError("Missing Blocks World object declaration")
    return re.sub(r"(?<!\S)-\s+[^\s()]+", "", declaration[1]).split()


def block_rows(seed):
    domain = (BW / "generated_domain.pddl").read_text()
    strata = {3: [], 4: [], 5: []}
    paths = [BW / "generated_domain.pddl"]
    for folder, count in (("generated_basic_3", 100), ("generated_basic", 500)):
        for i in range(1, count + 1):
            path = BW / folder / f"instance-{i}.pddl"
            problem = path.read_text()
            n = len(block_objects(problem))
            if n not in strata:
                raise ValueError(f"Unexpected number of blocks at {path}: {n}")
            strata[n].append((path, problem))
            paths.append(path)
    rng = random.Random(seed)
    rows = []
    for n, group in strata.items():
        for path, problem in rng.sample(group, 50):
            ident = path.relative_to(BW).as_posix()
            rows.append({"id": ident, "benchmark": "planbench", "source": {"blocks": n, "problem": problem},
                         "prompt": domain + "\n" + problem + "\nFind an executable plan reaching the goal. "
                         "Output only <plan> followed by PDDL actions, one per line, then </plan>. "
                         "Use object names from the problem, no step numbers or commentary."})
    return rows, paths


def facts(text):
    return {tuple(s.split()) for s in re.findall(r"\(([^()]+)\)", text)}


def block_score(source, text):
    """Exact STRIPS transitions of generated_domain.pddl. Optional independent VAL check."""
    problem = source["problem"]
    objects = set(block_objects(problem))
    initial, goal = problem.split("(:init")[1].split("(:goal")
    state = facts(initial)
    match = re.fullmatch(r"\s*<plan>((?:\s*\([a-z -]+\)\s*)*)</plan>\s*", text.lower())
    if not match:
        return {"pass_all": 0, "decoded": 0}
    actions = re.findall(r"\(([^()]+)\)", match[1])
    ok = True
    for action in actions:
        op, *args = action.split() or [""]
        if (op not in ("pick-up", "put-down", "stack", "unstack") or not set(args) <= objects
                or len(args) != (2 if op in ("stack", "unstack") else 1)):
            return {"pass_all": 0, "decoded": 0}
        x, y = args[0], args[-1]
        clear, table, hand, hold = ("clear", x), ("ontable", x), ("handempty",), ("holding", x)
        base, on = ("clear", y), ("on", x, y)
        before, after = ({clear, table, hand}, {hold}) if op in ("pick-up", "put-down") else (
            {clear, on, hand}, {hold, base})
        if op in ("put-down", "stack"):
            before, after = after, before
        if not before <= state:
            ok = False
            break
        state = (state - before) | after
    ok = ok and facts(goal) <= state
    validator = os.environ.get("PLANBENCH_VAL")
    if validator:
        with tempfile.TemporaryDirectory() as tmp:
            p, a = Path(tmp) / "task.pddl", Path(tmp) / "plan.txt"
            p.write_text(problem)
            a.write_text("".join(f"({act})\n" for act in actions))
            result = subprocess.run([validator, str(BW / "generated_domain.pddl"), str(p), str(a)],
                                    capture_output=True, text=True, timeout=20)
            if ("Plan valid" in result.stdout) != ok:
                raise ValueError("VAL and STRIPS disagree; inspect decoded plan")
    return {"pass_all": int(ok), "decoded": 1, "n_actions": len(actions),
            "validator": "STRIPS+VAL" if validator else "STRIPS"}
