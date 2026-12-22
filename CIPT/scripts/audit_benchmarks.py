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
from common.official_benchmarks import instruction_score, naturalplan_score, table_score


def audit(directory):
    results, errors = {}, []
    for name in ("ifeval", "ifbench", "muldimif", "naturalplan"):
        rows = [json.loads(line) for line in (directory / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]
        counts = Counter()
        for row in rows:
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    if name in ("ifeval", "ifbench"):
                        instruction_score(row["source"], "This is a short test response.", name)
                    elif name == "muldimif":
                        table_score(row["source"], "This is a short test response.")
                    else:
                        score = naturalplan_score(row["source"], "SOLUTION: " + " ".join(row["source"]["golden_plan"]))
                        if not score["pass_all"]:
                            raise ValueError("Released gold fails native-format roundtrip")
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
