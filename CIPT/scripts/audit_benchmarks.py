#!/usr/bin/env python
"""Check every evaluation record/scorer without fabricating model scores."""
import argparse
from collections import Counter
import contextlib
import io
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common.official_benchmarks import (cfbench_score,
                                        instruction_score, naturalplan_score, table_score)


def solve_blocks(source):
    """Independent reference plan: clear every stack, then build goals bottom-up."""
    from common.planning_benchmarks import facts
    initial, target = source["problem"].split("(:init")[1].split("(:goal")
    positions = {x[1]: x[2] for x in facts(initial) if x[0] == "on"}
    goal = {x[1]: x[2] for x in facts(target) if x[0] == "on"}
    actions = []
    while positions:
        x = min(set(positions) - set(positions.values()))
        actions.extend([f"(unstack {x} {positions.pop(x)})", f"(put-down {x})"])
    while goal:
        x = min(x for x, y in goal.items() if y not in goal)
        actions.extend([f"(pick-up {x})", f"(stack {x} {goal.pop(x)})"])
    return "\n".join(actions)


def audit(directory, tokenizer=None, max_tokens=4096, max_model_len=32768):
    if tokenizer:
        from transformers import AutoTokenizer
        from evaluate_benchmarks import chat_prompt
        tok = AutoTokenizer.from_pretrained(tokenizer, local_files_only=True)
    results, errors = {}, []
    names = ["ifeval", "ifbench", "muldimif", "naturalplan", "complexbench", "followbench", "cfbench", "travelplanner", "planbench", "infobench"]
    for name in names:
        file = directory / f"{name}.jsonl"
        if not file.is_file():
            errors.append({"benchmark": name, "error": "missing file"})
            continue
        rows = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
        if len({r["id"] for r in rows}) != len(rows) or any(r["benchmark"] != name for r in rows):
            errors.append({"benchmark":name, "error":"Duplicate IDs or benchmark mismatch"})
        counts = Counter()
        if tokenizer:
            sizes = []
            for start in range(0, len(rows), 64):
                chunk = rows[start:start+64]
                encoded = tok([chat_prompt(tok,r) for r in chunk], add_special_tokens=False)["input_ids"]
                for row, ids in zip(chunk,encoded,strict=True):
                    sizes.append(len(ids))
                    if len(ids)+max_tokens > max_model_len:
                        errors.append({"benchmark":name,"id":row["id"],"error":"Generation exceeds context limit"})
            counts["longest_prompt_tokens"] = max(sizes, default=0)
        for row in rows:
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    from common.released_judges import info_score, complex_score, follow_score
                    from common.planning_benchmarks import travel_score, block_score
                    if name == "infobench":
                        class Yes:
                            def complete(self, prompt, history=()): return "YES"
                        if not info_score(row["source"], "test", Yes())["pass_all"]:
                            raise ValueError("InfoBench mock failed")
                    elif name == "planbench":
                        actions = solve_blocks(row["source"])
                        if not block_score(row["source"], "<plan>" + actions + "</plan>")["pass_all"]:
                            raise ValueError("Feasible plan rejected")
                        if block_score(row["source"], "<plan>(stack a b)</plan>")["pass_all"]:
                            raise ValueError("Infeasible plan accepted")
                    elif name == "travelplanner":
                        from common.planning_benchmarks import FIELDS
                        plan = [dict(day=i+1, **dict.fromkeys(FIELDS, "-")) for i in range(row["source"]["days"])]
                        score = travel_score(row["source"], "<plan>" + json.dumps(plan) + "</plan>")
                        if score["pass_all"] or not score["decoded"] or "error" in score:
                            raise ValueError(f"TravelPlanner malformed negative check: {score}")
                    elif name in ("ifeval", "ifbench"):
                        instruction_score(row["source"], "This is a short test response.", name)
                    elif name == "muldimif":
                        table_score(row["source"], "This is a short test response.")
                    elif name == "naturalplan":
                        score = naturalplan_score(row["source"], "SOLUTION: " + " ".join(row["source"]["golden_plan"]))
                        if not score["pass_all"]:
                            raise ValueError("Released gold fails native-format roundtrip")
                    elif name == "cfbench":
                        source = row["source"]
                        class ContractJudge:
                            model = "contract-only"
                            def complete(self, prompt, **kwargs):
                                return "\n\n".join(f"{c[0]}\t1" for c in source["criteria"])
                        cfbench_score(source, "contract audit response", ContractJudge())
                    elif name == "complexbench":
                        source = row["source"]
                        if not source.get("scoring_questions") or not source.get("instruction_en"):
                            raise ValueError("ComplexBench instruction/questions missing")
                        class ContractJudge:
                            model = "contract-only"
                            def complete(self, prompt, **kwargs):
                                return "答案：是" if "答案" in prompt else "all"
                        complex_score(source, "contract audit response", ContractJudge())
                    elif name == "followbench":
                        source = row["source"]
                        if not source.get("instruction") or source.get("level") not in range(6):
                            raise ValueError("FollowBench instruction/level invalid")
                        class ContractJudge:
                            model = "contract-only"
                            def complete(self, prompt, **kwargs):
                                return str(["YES"] * source["level"])
                        follow_score(source, "contract audit response", ContractJudge())
                counts["scorer_contract_ok"] += 1
            except Exception as exc:
                errors.append({"benchmark": name, "id": row["id"], "error": repr(exc)})
        results[name] = {"n": len(rows), **dict(counts)}
    return {"purpose": "scorer/data contract audit; not model evaluation", "benchmarks": results, "errors": errors, "ok": not errors}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tokenizer")
    ap.add_argument("--data", type=Path, default=ROOT / "data/processed/benchmarks/official_eval_v6")
    ap.add_argument("--out", type=Path, default=ROOT / "docs/evidence/official_benchmarks_contract_audit.json")
    args = ap.parse_args()
    result = audit(args.data,args.tokenizer)
    if args.tokenizer:
        result.update(tokenizer=Path(args.tokenizer).name, max_model_len=32768, max_tokens=4096)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["ok"] else 1)
