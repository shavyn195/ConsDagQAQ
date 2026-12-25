"""Post-hoc stress test of jointly binding cost and time limits. Evaluation only."""
from collections import Counter
import argparse
import copy
import json
from pathlib import Path
import random

import _bootstrap
from cmdpo.data import read_jsonl, write_jsonl
from ciptlib.edits import canonical_script
from ciptlib.pairs import load_world, _candidate_pool, optimal_workflows
from ciptlib.world import feasible
from common.provenance import bind_run, fingerprint_files


def couple(r):
    """Keep intervention, baseline and catalogue fixed. Tighten shared caps before reranking."""
    new = copy.deepcopy(r)
    world = load_world(r)
    base = [world["tools"][n] for n in r["baseline"]]
    total = sum(t.cost for t in base)
    duration = sum(t.duration for t in base)
    kind = r["kind"]
    # Slack uses tool price/time ranges. Never inspect learner outputs or winners.
    if kind in ("forbid_swap","must_use_swap"):
        cash,minutes = 4,8
    elif kind=="ordering_swap":
        cash,minutes = world["tools"]["audit"].cost,world["tools"]["audit"].duration
    else:
        multiplier = random.Random(f"caps:{r['seed']}").choice([1,2])
        cash,minutes = 15*multiplier,29*multiplier
    caps = {"budget":round(total+cash,1),"deadline":duration+minutes}
    changed = {}
    for k in ("0","1"):
        # In-memory pairs can share predicate objects across both contexts.
        # Each request must still be updated against the original numeric span.
        cs = new["c_"+k] = [dict(c) for c in r["c_"+k]]
        explicit = "request_"+k+"_explicit"
        for i,c in enumerate(cs):
            t=c["type"]
            if i==r["intervention"]["index"] or t not in caps:
                continue
            old = c["value"]
            v = min(old,caps[t])
            fmt = "$"+"{:g}" if t=="budget" else "{:g} minutes"
            if fmt.format(old) not in new[explicit]:
                raise ValueError("Cannot update explicit evidence")
            new[explicit] = new[explicit].replace(fmt.format(old),fmt.format(v),1)
            c["value"] = v
            changed[t] = v
    new["world"]["policy"].update(changed)
    w = load_world(new)
    fixed = dict(n.rsplit("_",1) for n in new["baseline"])
    pool = _candidate_pool(w,fixed)[0]
    c0, c1 = new["c_0"], new["c_1"]
    left,right = (optimal_workflows(pool,w,cs) for cs in (c0,c1))
    if not left or not right:
        return None,"no_solution_within_two_edits"
    (a,da),(b,db) = left[0],right[0]
    new["optimal_counts"] = [len(left),len(right)]
    if a==b or feasible(w,a,c1) or feasible(w,b,c0)!=r["necessity"]:
        return None,"lost_reversal"
    if r["necessity"] and (da!=0 or db<=da):
        return None,"not_necessary"
    if not feasible(w,new["baseline"],[]):
        raise ValueError("Invalid baseline policy")
    if len(canonical_script(w,new["baseline"],a))!=da or len(canonical_script(w,new["baseline"],b))!=db:
        raise ValueError("Incorrect edit cost")
    new.update(a=a,b=b,d_a=da,d_b=db,stress="shared_caps_v1")
    return new,None


def build(records):
    kept, failures, changed = [],Counter(),0
    for record in records:
        new, why = couple(record)
        if why:
            failures[record["kind"]+"/"+why]+=1
        else:
            kept.append(new)
            changed += int(record["a"]!=new["a"] or record["b"]!=new["b"])
    summary={"protocol":"shared_caps_v1","total":len(records),"kept":len(kept),
             "changed_winner":changed,"discarded":dict(failures),"by_kind":dict(Counter(r["kind"] for r in kept)),
             "depths":dict(Counter(str(r[k]) for r in kept for k in ("d_a","d_b")))}
    return kept,summary


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--data",required=True,type=Path)
    ap.add_argument("--out",required=True,type=Path)
    a=ap.parse_args()
    if (a.out/"pairs.jsonl").exists() and not (a.out/"experiment.identity.json").exists():
        raise ValueError("Choose a new challenge output directory")
    path = a.data/"pairs.jsonl"
    bind_run(a.out,{"protocol":"shared_caps_v1","input":fingerprint_files([path,Path(__file__)])})
    records=read_jsonl(path)
    kept,stats=build(records)
    if not kept:
        raise ValueError("No valid interventions")
    selected={r["id"] for r in kept}
    write_jsonl(a.out/"pairs.jsonl",kept)
    write_jsonl(a.out/"original_matched.jsonl",[r for r in records if r["id"] in selected])
    write_jsonl(a.out/"stats.json",[stats])
    print(json.dumps(stats))
