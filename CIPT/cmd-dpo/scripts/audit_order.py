"""Replay both travel verifiers on unchanged raw plans. No model calls."""
import argparse
from collections import Counter
import json
from pathlib import Path
import random
import _bootstrap
from cmdpo import dccg, schema, verifier


def compare(folder):
    counts = Counter()
    examples = []
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    with (folder / "pairs.jsonl").open(encoding="utf-8") as src:
        for line in src:
            pair = json.loads(line)
            if pair["domain"] != "travel":
                continue
            kb = dccg.build_world(random.Random(pair["seed"]), **manifest.get("travel_world_kwargs", {}))
            for side in ("chosen","rejected"):
                plan, err = schema.parse_plan(pair[side]["text"])
                if err:
                    raise ValueError(err)
                old, new, extra = [verifier.verify_travel(plan,pair["profile"],kb,validation=v)
                                   for v in ("legacy_sorted_v9","paper","robustness")]
                counts[side] += 1
                counts[side+"_feasibility_changed"] += int(old.feasible != new.feasible)
                counts[side+"_severity_changed"] += int(abs(old.delta_v-new.delta_v)>1e-8)
                counts[side+"_paper_pass"] += int(new.feasible)
                counts[side+"_robustness_pass"] += int(extra.feasible)
                if (old.feasible != new.feasible or abs(old.delta_v-new.delta_v)>1e-8) and len(examples)<8:
                    examples.append(dict(id=pair["id"], side=side, old=old.raw_severity,new=new.raw_severity))
    return {"source":str(folder), "counts":dict(counts), "examples":examples}


if __name__ == "__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--data",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    args=ap.parse_args()
    result=compare(args.data)
    args.out.parent.mkdir(exist_ok=True,parents=True)
    args.out.write_text(json.dumps(result,indent=2)+"\n",encoding="utf-8")
    print(result["counts"])
