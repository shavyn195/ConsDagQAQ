"""Offline recalculation of compiler accuracy, rule baseline and verified generation results."""
import argparse
from collections import Counter
import json
from pathlib import Path

import _bootstrap
from challenge import rule_control, summarize, limited_search, rephrase
from ciptlib.compiler import compiler_metrics
from ciptlib.paired_metrics import paired_decisions, compare_worlds, edit_diagnostics
from ciptlib.inference import verify_with_baseline
from ciptlib.edits import apply_edits, parse_script
from ciptlib.pairs import load_world
from ciptlib.train import context_constraints
from ciptlib.world import feasible
from cmdpo.data import read_jsonl
from common.provenance import fingerprint_files


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def replay(records, rows, budget):
    """Use generated strings to check decision, cost, labels and denominator independently."""
    by_id = {r["id"]:r for r in records}
    if len(rows) != 5*len(records):
        raise ValueError("Missing or extra generated rows")
    if {(r["id"],r["form"],r["which"]) for r in rows} != {
            (gid,f,k) for gid in by_id for f in ("explicit","implicit","unconstrained")
            for k in (("0",) if f=="unconstrained" else ("0","1"))}:
        raise ValueError("Mismatched generation IDs")
    errors=Counter()
    for row in rows:
        rec = by_id[row["id"]]
        w, form, k = load_world(rec), row["form"], row["which"]
        cs = context_constraints(rec,"predicted",form,k)
        candidates = row.get("generated",[])
        if len(candidates) != (budget if cs is not None else 0):
            raise ValueError("Attempt count changed")
        solutions = []
        scores = row.get("candidate_logps")
        if scores is not None:
            import math
            if len(scores) != len(candidates) or not all(math.isfinite(x) for x in scores):
                raise ValueError("Malformed likelihood evidence")
        for index,text in enumerate(candidates):
            try:
                script = parse_script(text)
                g = apply_edits(w,rec["baseline"],script)
            except (ValueError, TypeError):
                errors["invalid_script"]+=1
                continue
            if feasible(w,g,cs):
                solutions.append((len(script),g,index,script))
            else:
                errors["rejected_by_verifier"]+=1
        if bool(solutions)!=row["accepted"]:
            raise ValueError("Wrong verifier decision")
        if row["accepted"]:
            if scores is not None:
                cost, graph, j, script = min(solutions, key=lambda s:(s[0],-scores[s[2]]))
                if (row["workflow"],row.get("script"),row.get("logp")) != (graph,script,scores[j]):
                    raise ValueError("Wrong likelihood tie break")
            if (row["edit_cost"],row["workflow"]) not in [(s[0],s[1]) for s in solutions] or row["edit_cost"]!=min(s[0] for s in solutions):
                raise ValueError("Chosen workflow is not a minimum-cost verified proposal")
        gold=[] if form=="unconstrained" else rec["c_"+k]
        succeeded=bool(row["accepted"] and feasible(w,row["workflow"],gold))
        if succeeded!=row["success"]:
            raise ValueError("Gold scoring mismatch")
    return dict(errors)


def baseline_slot(records, rows):
    """Replay the same beam pool. This compares selection, not a different decoding run."""
    by_id = {r["id"]: r for r in records}
    decisions = []
    for row in rows:
        gid, form, k = row["id"],row["form"],row["which"]
        rec = by_id[gid]
        w = load_world(rec)
        cs = context_constraints(rec,"predicted",form,k)
        decision = dict(id=gid,form=form,which=k,accepted=False,success=False)
        if cs is not None:
            generated = row["generated"]
            scores = row.get("candidate_logps")
            if len(generated)>2 and scores is None:
                raise ValueError("Cannot compare beam scores")
            proposals = list(zip(generated, scores or [0.]*len(generated), strict=True))
            decision.update(verify_with_baseline(w,rec["baseline"],cs,proposals))
            gold = [] if form == "unconstrained" else rec[f"c_{k}"]
            decision["success"] = decision["accepted"] and feasible(w,decision["workflow"],gold)
        decisions.append(decision)
    return decisions


def audit(folder,data):
    identity=load(folder/"experiment.identity.json")
    if identity["test"]!=fingerprint_files([data/"pairs.jsonl"]):
        raise ValueError("Changed evaluation dataset")
    result=load(folder/"summary.json")
    original=read_jsonl(data/"pairs.jsonl")
    result["proposal_stats"]=load(data/"stats.json")
    result["source_data"]=identity["test"]
    for name,profile in result["profiles"].items():
        if name not in ("original","rephrased"):
            raise ValueError(name)
        records = original if name=="original" else [rephrase(r) for r in original]
        shards = list((folder/name/"compiler_shards").iterdir())
        if len(shards)!=1:
            raise ValueError("Ambiguous prediction directory")
        preds={}
        for path in sorted(shards[0].glob("*.json")):
            d=load(path)
            if set(preds)&d.keys():
                raise ValueError("Duplicate prediction")
            preds.update(d)
        if set(preds)!={r["id"] for r in records}:
            raise ValueError("Wrong compiler denominator")
        for r in records:
            r["pred"]=preds[r["id"]]
        profile["compiler"]=compiler_metrics(records,preds)
        rules = rule_control(records)
        profile["search"]["rule_one"]=summarize(rules)
        decisions = {}
        for form in ("explicit", "implicit"):
            decisions["rule_one",form,1] = paired_decisions(records, rules, form)
        for key,val in profile["search"].items():
            if key.isnumeric() and summarize(limited_search(records,int(key)))!=val:
                raise ValueError("Changed search results")
        for arm,report in profile["models"].items():
            for key in list(report):
                if not key.isnumeric():
                    continue
                gen=load(folder/arm/name/f"generated_{key}.json")
                if summarize(gen["rows"])!=report[key]:
                    raise ValueError("Recorded metrics do not match responses")
                report.setdefault("candidate_errors",{})[key]=replay(records,gen["rows"],int(key))
                report.setdefault("edits",{})[key] = {
                    form: edit_diagnostics(records,gen["rows"],form)
                    for form in ("explicit","implicit","unconstrained")}
                if int(key) > 1:
                    checked = baseline_slot(records,gen["rows"])
                    report.setdefault("baseline_slot",{})[key] = {
                        form: {field: value for field,value in edit_diagnostics(records,checked,form).items()
                               if "top1" not in field}
                        for form in ("explicit","implicit","unconstrained")}
                for form in ("explicit","implicit"):
                    decisions[arm,form,int(key)] = paired_decisions(records,gen["rows"],form)
        profile["paired"] = {}
        for (arm,form,k), values in decisions.items():
            ref = decisions.get(("planner_sft",form,k))
            if ref and arm != "planner_sft":
                profile["paired"][f"{arm}/{form}/k{k}_vs_planner_sft"] = compare_worlds(ref,values)
    return result


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--folder",required=True,type=Path)
    ap.add_argument("--data",required=True,type=Path)
    ap.add_argument("--out",required=True,type=Path)
    a=ap.parse_args()
    result=audit(a.folder,a.data)
    a.out.parent.mkdir(exist_ok=True,parents=True)
    a.out.write_text(json.dumps(result,indent=2)+"\n",encoding="utf8",newline="\n")
    for name,part in result["profiles"].items():
        print(name,part["compiler"]["exact_match"],"single rule",part["search"]["rule_one"]["implicit"])
