"""Disjoint frozen-proposal evaluation. No training or automatic model-based repair."""
from collections import Counter, defaultdict
import argparse
import copy
import gc
import json
from pathlib import Path
import time
import torch

import _bootstrap
from ciptlib.compiler import compiler_metrics
from ciptlib.inference import evaluate_generated, evaluate_symbolic
from ciptlib.pairs import load_world, _candidate_pool
from ciptlib.train import context_constraints, evaluate_planner
from ciptlib.world import feasible
from cmdpo.data import set_chat_kwargs, read_jsonl
from common.device_config import load_device_config
from common.modeling import load_peft
from common.preflight import preflight
from common.provenance import bind_run, fingerprint_files
from common.runtime import set_seed
from run_cipt import predict_shards, atomic_json
from frozen_proposals import PROTOCOL


def description(tool):
    if tool == "audit":
        return "the optional verification step"
    stage, version = tool.rsplit("_",1)
    prop = "lower-priced" if version == "a" else "quicker"
    return f"the {prop} {stage} option"


def alternate_clause(c, options, implicit):
    t = c["type"]
    if t == "release":
        from ciptlib.release import clause
        return clause(c,implicit,alternate=True) if implicit else "please "+clause(c)
    if t in ("budget","deadline","data_policy"):
        v = c.get("value",c.get("level"))
        if implicit:
            option = options.get("restricted_"+t) == v
            name = {"budget":"spending cap","deadline":"time limit","data_policy":"data classification ceiling"}[t]
            return f"apply the {'restricted' if option else 'standard'} workspace {name}"
        if t == "budget":
            return f"the maximum bill is {v:g} dollars"
        if t == "deadline":
            return f"allow at most {v:g} minutes from start to finish"
        return f"limit every tool to {v} data or a lower classification"
    if t in ("must_use","forbid"):
        what = description(c["tool"]) if implicit else c["tool"]
        return ("include " if t=="must_use" else "exclude ") + what
    if t == "ordering":
        first, second = c["first"], c["second"]
        if implicit:
            first, second = description(first), description(second)
        return f"schedule {second} after {first}"
    raise ValueError(f"Unsupported paraphrase type {t}")


def rephrase(r):
    """Template shift alone. Preserve clause order, meaning, evidence convention and xN."""
    new = copy.deepcopy(r)
    for k in ("0","1"):
        for form in ("explicit","implicit"):
            prefix = ("Please set up the reporting workflow under these rules: " if form=="explicit"
                      else "Please set up the reporting workflow. ")
            clauses = [alternate_clause(c, r["world"]["policy_options"], form=="implicit") for c in r["c_"+k]]
            new[f"request_{k}_{form}"] = prefix + "; ".join(clauses) + "."
    return new


def screen(training, evaluation):
    def worlds(rows):
        return {json.dumps(r["world"]["tools"],sort_keys=True) for r in rows}
    for key in ("seed","id"):
        keys = {r[key] for r in evaluation}
        if len(keys) != len(evaluation) or keys.intersection(r[key] for r in training):
            raise ValueError(f"Duplicate or overlapping {key}")
    if len(worlds(evaluation)) != len(evaluation) or worlds(evaluation) & worlds(training):
        raise ValueError("Repeated catalogue")
    if not evaluation or any(r.get("proposal_source") != PROTOCOL for r in evaluation):
        raise ValueError("Expected a separate frozen-proposal split")


def rule_proposal(world, baseline, cs):
    """Single deterministic candidate, no labels and no verifier calls.

    Resolve required/prohibited tools, then sort available replacements by
    savings for each numeric cap. No backtracking. The caller checks the script.
    """
    from ciptlib.edits import canonical_script
    from ciptlib.world import LEVEL_ORDER
    tools = world["tools"]
    if "release" in world:
        conditions = [c for c in cs if c["type"]=="release"]
        if not conditions:
            return []
        constraint = conditions[0]
        dest = constraint["recipient"]
        mandatory = world["release"]["rules"][dest]
        graph = baseline[:-1]
        if "internal" in (mandatory["clearance"],constraint["clearance"]):
            graph += ["sanitize"]
        if constraint["approval"] or mandatory["approval"]:
            graph += ["approve"]
        graph += [next(t for t,r in world["release"]["recipients"].items() if r == dest)]
        try:
            return canonical_script(world, baseline, graph)
        except ValueError:
            return None
    forbid = {c["tool"] for c in cs if c["type"]=="forbid"}
    must = {c["tool"] for c in cs if c["type"]=="must_use"}
    ceiling = min([LEVEL_ORDER[c["level"]] for c in cs if c["type"]=="data_policy"]+
                  [LEVEL_ORDER[world["policy"]["data_policy"]]])
    selected, choices = [], []
    for base in baseline:
        names = [t.name for t in tools.values() if t.stage==tools[base].stage]
        required = must.intersection(names)
        candidates = [n for n in names if n not in forbid and LEVEL_ORDER[tools[n].data_level]<=ceiling
                      and (not required or n in required)]
        if not candidates:
            return None
        selected.append(base if base in candidates else candidates[0])
        choices.append(candidates)
    audit = "audit" in must
    for name,field in (("budget","cost"),("deadline","duration")):
        cap = min([c["value"] for c in cs if c["type"]==name]+[world["policy"][name]])
        def value(t):
            return getattr(tools[t],field)
        remaining = sum(value(t) for t in selected) + (value("audit") if audit else 0) - cap
        savings = sorted([(value(selected[i])-value(n),i,n) for i,opts in enumerate(choices)
                          for n in opts if value(n) < value(selected[i])],reverse=True)
        for saved, i, n in savings:
            if remaining <= 1e-8:
                break
            remaining -= saved
            selected[i] = n
    if audit:
        after = any(c["type"]=="ordering" and c["second"]=="audit" for c in cs)
        selected.insert(3 if after else 2,"audit")
    try:
        return canonical_script(world,baseline,selected)
    except ValueError:
        return None


def rule_control(records):
    from ciptlib.inference import select_verified
    rows = []
    for rec in records:
        world = load_world(rec)
        for form in ("explicit","implicit","unconstrained"):
            for k in (("0",) if form=="unconstrained" else ("0","1")):
                cs = context_constraints(rec,"predicted",form,k)
                row = dict(id=rec["id"],kind=rec["kind"],form=form,which=k,accepted=False,success=False)
                if cs is None:
                    row["reason"]="compile_failure"
                else:
                    script=rule_proposal(world,rec["baseline"],cs)
                    chosen=select_verified(world,rec["baseline"],cs,[(json.dumps(script),0.)])
                    row.update(chosen)
                    if row["accepted"]:
                        gold = [] if form=="unconstrained" else rec["c_"+k]
                        row["success"]=bool(feasible(world,row["workflow"],gold))
                rows.append(row)
    return rows


def limited_search(records, budget):
    """Uninformed search. Same constraint checker, in fixed edit-cost order. No label lookups to rank."""
    rows = []
    for rec in records:
        w = load_world(rec)
        fixed = dict(n.rsplit("_",1) for n in rec["baseline"])
        pool = sorted(_candidate_pool(w, fixed)[0], key=lambda item:item[1])
        for form in ("explicit","implicit","unconstrained"):
            for k in (("0",) if form=="unconstrained" else ("0","1")):
                cs = context_constraints(rec,"predicted",form,k)
                entry = dict(id=rec["id"], kind=rec["kind"], reversal=rec["reversal"], form=form,
                             which=k, accepted=False, success=False, checks=0)
                if cs is None:
                    entry["reason"] = "compile_failure"
                else:
                    for g,cost in pool[:budget]:
                        entry["checks"] += 1
                        if feasible(w,g,cs):
                            truth = [] if form=="unconstrained" else rec["c_"+k]
                            entry.update(accepted=True,success=bool(feasible(w,g,truth)),edit_cost=cost,workflow=g)
                            break
                rows.append(entry)
    return rows


def summarize(rows):
    out = {}
    for form in ("explicit","implicit","unconstrained"):
        group = [r for r in rows if r["form"]==form]
        gids = defaultdict(dict)
        for r in group:
            if r["which"] in gids[r["id"]]:
                raise ValueError("Duplicate generated row")
            gids[r["id"]][r["which"]] = r
        keys = {"0"} if form=="unconstrained" else {"0","1"}
        if not gids or any(set(v)!=keys for v in gids.values()):
            raise ValueError("Missing intervention side")
        out[form] = {"n":len(group), "success":sum(r["success"] for r in group),
             "false_accept":sum(r["accepted"] and not r["success"] for r in group),
             "empty_success":sum(r["success"] and not r["edit_cost"] for r in group),
             "compile_failure":sum(r.get("reason")=="compile_failure" for r in group),
             "worlds":len(gids), "all_sides":sum(all(x["success"] for x in pair.values()) for pair in gids.values())}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--run-root",type=Path,required=True)
    ap.add_argument("--training-data",type=Path,required=True)
    ap.add_argument("--eval-data",type=Path,required=True)
    ap.add_argument("--out",type=Path,required=True)
    ap.add_argument("--budgets",nargs="+",type=int,default=[1,4])
    ap.add_argument("--arms",nargs="+",default=["planner_sft","cipt"])
    a = ap.parse_args()
    if any(k not in (1,2,4,8) for k in a.budgets) or len(set(a.budgets))!=len(a.budgets):
        raise ValueError("Use distinct proposal limits from 1,2,4,8")
    if any(Path(arm).name!=arm or arm in ("","..") for arm in a.arms):
        raise ValueError("Invalid arm")
    cfg = load_device_config(a.device_config)
    set_chat_kwargs(cfg)
    preflight(cfg,"cipt_challenge")
    run = json.loads((a.run_root/"experiment.identity.json").read_text(encoding="utf8"))
    set_seed(run["seed"])
    if run["config"]!=cfg.raw or run["data"]!=fingerprint_files([a.training_data/"pairs.jsonl"]):
        raise ValueError("Wrong training context")
    original = read_jsonl(a.eval_data/"pairs.jsonl")
    screen(read_jsonl(a.training_data/"pairs.jsonl"),original)
    def signature(arm):
        path = a.run_root/arm/"adapter"
        if not (path/"adapter_model.safetensors").is_file():
            raise FileNotFoundError(path)
        return fingerprint_files(sorted(path.glob("*")))
    ident = {"protocol":"challenge_v1","train":run,"test":fingerprint_files([a.eval_data/"pairs.jsonl"]),
             "compiler":signature("compiler"),"source":fingerprint_files([Path(__file__),
             *sorted((Path(__file__).parents[1]/"ciptlib").glob("*.py"))])}
    bind_run(a.out,ident)
    variants = {"original":original,"rephrased":[rephrase(r) for r in original]}
    result = {"seed":run["seed"], "worlds":len(original),"by_kind":dict(Counter(r["kind"] for r in original)),
              "budget_unit":"maximum proposed edits per request including invalid generations; no retries",
              "profiles":{}}
    atomic_json(a.out/"requested.json", {"arms":a.arms,"budgets":a.budgets})
    compiler, tok = load_peft(cfg,"cipt.compiler",a.run_root/"compiler",trainable=False)
    compiler.to(cfg.resolve_device())
    for name,records in variants.items():
        folder = a.out/name
        folder.mkdir(exist_ok=True,parents=True)
        preds = predict_shards(cfg,compiler,tok,records,folder,ident)
        for r in records:
            r["pred"] = preds[r["id"]]
        part = {"compiler":compiler_metrics(records,preds),"search":{},"models":{}}
        result["profiles"][name] = part
        rule_rows = rule_control(records)
        part["search"]["rule_one"] = summarize(rule_rows)
        atomic_json(folder/"rule_one.json",rule_rows)
        symbolic = evaluate_symbolic(records,"predicted")
        part["search"]["full"] = symbolic["forms"]
        atomic_json(folder/"symbolic.json",symbolic)
        for k in a.budgets:
            rows = limited_search(records,k)
            part["search"][str(k)] = summarize(rows)
            atomic_json(folder/f"search_{k}.json",rows)
    del compiler
    gc.collect()
    torch.cuda.empty_cache()
    for arm in a.arms:
        bind_run(a.out/arm,{"adapter":signature(arm)})
        model,tok = load_peft(cfg,"cipt.planner",a.run_root/arm,trainable=False)
        model.to(cfg.resolve_device()).eval()
        for name,records in variants.items():
            directory = a.out/arm/name
            directory.mkdir(exist_ok=True,parents=True)
            pref = evaluate_planner(cfg,model,tok,records,constraints="predicted")
            atomic_json(directory/"preference.json",pref)
            part = {"preference":{f:s["both_all"] for f,s in pref["forms"].items()}}
            result["profiles"][name]["models"][arm] = part
            for k in a.budgets:
                path = directory/f"generated_{k}.json"
                if path.exists():
                    data = json.loads(path.read_text(encoding="utf8"))
                else:
                    start=time.monotonic()
                    data=evaluate_generated(cfg,model,tok,records,"predicted",k)
                    data["seconds"]=time.monotonic()-start
                    atomic_json(path,data)
                if len(data["rows"]) != 5*len(records) or data["candidates"] != k:
                    raise ValueError("Inconsistent evaluation cache")
                part[str(k)] = summarize(data["rows"])
                print(name,arm,k,part[str(k)]["implicit"],flush=True)
        del model
        gc.collect()
        torch.cuda.empty_cache()
    atomic_json(a.out/"summary.json",result)


if __name__=="__main__":
    main()
