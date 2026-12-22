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
from common.official_benchmarks import (cfbench_score, complexbench_score, followbench_score,
                                        instruction_score, naturalplan_score, table_score)


def audit(directory):
    results, errors = {}, []
    names = ["ifeval", "ifbench", "muldimif", "naturalplan", "complexbench", "followbench", "cfbench"]
    for name in names:
        file = directory / f"{name}.jsonl"
        if not file.is_file():
            continue
        rows = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line.strip()]
        counts = Counter()
        for row in rows:
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    if name in ("ifeval", "ifbench"):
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
                                return json.dumps([1] * len(source["scoring_questions"]))
                        complexbench_score(source, "contract audit response", ContractJudge())
                    elif name == "followbench":
                        source = row["source"]
                        if not source.get("instruction") or source.get("level") not in range(6):
                            raise ValueError("FollowBench instruction/level invalid")
                        class ContractJudge:
                            model = "contract-only"
                            def complete(self, prompt, **kwargs):
                                return "[1]"
                        followbench_score(source, "contract audit response", ContractJudge())
                counts["scorer_contract_ok"] += 1
            except Exception as exc:
                errors.append({"benchmark": name, "id": row["id"], "error": repr(exc)})
        results[name] = {"n": len(rows), **dict(counts)}
    return {"purpose": "scorer/data contract audit; not model evaluation", "benchmarks": results, "errors": errors, "ok": not errors}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", type=Path, default=ROOT / "data/processed/benchmarks/official_eval_v1")
    ap.add_argument("--out", type=Path, default=ROOT / "docs/evidence/official_benchmarks_contract_audit.json")
    args = ap.parse_args()
    result = audit(args.data)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["ok"] else 1)
