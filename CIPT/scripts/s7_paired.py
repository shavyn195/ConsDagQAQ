"""Replay paired S7–S9 and S12 outcomes from a verified local training snapshot, by seed."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
from statistics import mean

from rtmed_s7_quality import ROOT, MANIFEST, read, records, digest, require, score_outputs, weekday_conflict
from cmdpo import retail, schema

BASELINES = ("base", "sft", "dpo_plain", "cm_dpo_raw", "cm_dpo_nosoft")
SETTINGS = {
    "cm_dpo": ("normalized", True, True),
    "dpo_plain": ("normalized", False, False),
    "cm_dpo_raw": ("raw", True, True),
    "cm_dpo_nosoft": ("normalized", True, False),
}


def verify_arm(snapshot, files, seed, arm, inputs, tag="rtmed_s7_1600"):
    """Bind each scored arm to its training options and the SFT of this seed."""
    root=f"runs/rtx5090_v1/main/{tag}/{seed}"
    def identity(name):
        sha=files[f"{root}/{name}/experiment.identity.json"]
        require(re.fullmatch("[0-9a-f]{64}",sha),"Invalid identity hash")
        obj=snapshot.parent/"objects"/sha
        require(digest(obj)==sha,"Changed training identity")
        value=read(obj)
        source="sft.jsonl" if name=="sft" else "pairs.jsonl"
        require(value["seed"]==int(seed[-1]) and value["data"]==[dict(name=source,sha256=inputs[source])],
                "Wrong training seed or input")
        return value
    if arm=="base":
        return
    sft=identity("sft")
    if arm=="sft":
        return
    trained=identity(arm)
    require(trained["config"]==sft["config"] and trained["protocol"]==sft["protocol"],
            "Training protocol mismatch")
    require((trained["severity"],trained["margin"],trained["soft"])==SETTINGS[arm],
            "Ablation flags differ from the experiment plan")
    for name in ("adapter_config.json","adapter_model.safetensors"):
        expected=files[f"{root}/sft/adapter/{name}"]
        require([item["sha256"] for item in trained["sft"] if item["name"]==name]==[expected],
                "Wrong SFT initialization")


def outcomes(rows):
    result = []
    for row in rows:
        size = None
        if row["decoded"]:
            parser = retail if row["domain"]=="retail" else schema
            plan, _ = parser.parse_plan(schema.strip_trace(row["response"]))
            require(plan is not None, "Unreproducible parse")
            size = len(plan.items)
        result.append(dict(id=row["id"], domain=row["domain"], feasible=row["feasible"],
                           strict=row.get("robust_feasible",row["feasible"]), items=size))
    return result


def paired(left,right):
    ids = [(r["domain"],r["id"]) for r in left]
    require(len(set(ids))==len(ids)>0 and ids==[(r["domain"],r["id"]) for r in right],
            "Unpaired or duplicate outcomes")
    report = {}
    require(all(r["items"] is not None or not (r["feasible"] or r["strict"])
                for rows in (left,right) for r in rows), "Unparsed response counted as feasible")
    for metric in ("feasible","strict"):
        counts = Counter((a[metric],b[metric]) for a,b in zip(left,right))
        wins, losses = counts[False,True], counts[True,False]
        report[metric] = dict(both=counts[True,True], neither=counts[False,False],
                              cm_only=wins, baseline_only=losses, delta_pp=100*(wins-losses)/len(ids))
        lost = sum(a[metric] and b["items"] is None for a,b in zip(left,right))
        gained = sum(b[metric] and a["items"] is None for a,b in zip(left,right))
        parsed_delta = sum(int(b[metric])-int(a[metric]) for a,b in zip(left,right)
                           if a["items"] is not None and b["items"] is not None)
        require(parsed_delta+gained-lost == wins-losses, "Parse transition mismatch")
        report[metric+"_transitions"] = dict(pass_to_unparsed=lost, unparsed_to_pass=gained,
                                             net_passes_when_both_parsed=parsed_delta)
    diffs=[b["items"]-a["items"] for a,b in zip(left,right) if None not in (a["items"],b["items"])]
    report["items_when_both_parsed"] = dict(n=len(diffs),mean_change=mean(diffs) if diffs else None,
                                           longer=sum(d>0 for d in diffs),shorter=sum(d<0 for d in diffs))
    return report


def full_panel(data):
    """Descriptive, conditional on the three fitted models and fixed domain mix."""
    seeds = ("seed0", "seed1", "seed2")
    arms = (*BASELINES, "cm_dpo")
    if any(arm not in data.get(seed, {}) for seed in seeds for arm in arms):
        return None
    import numpy as np

    ids = [(r["domain"], r["id"]) for r in data[seeds[0]]["cm_dpo"]]
    require(len(ids) == len(set(ids)) > 0 and all(
        ids == [(r["domain"], r["id"]) for r in data[seed][arm]]
        for seed in seeds for arm in arms), "Unpaired panel")
    # Collapse repeated measurements before resampling, so every draw keeps
    # the same worlds for all methods, metrics and fitted seeds.
    draws, random_seed = 10000, 731
    rng = np.random.default_rng(random_seed)
    weights = np.zeros((draws, len(ids)), dtype=np.int32)
    strata = {}
    for domain in sorted({d for d, _ in ids}):
        idx = [i for i, (d, _) in enumerate(ids) if d == domain]
        strata[domain] = len(idx)
        weights[:, idx] = rng.multinomial(len(idx), np.full(len(idx), 1 / len(idx)), size=draws)
    comparisons = {}
    for metric in ("feasible", "strict"):
        values = np.array([[[int(r[metric]) for r in data[seed][arm]]
                            for seed in seeds] for arm in arms], dtype=np.int32)
        diff = values[-1] - values[:-1]
        per_seed = 100 * diff.mean(axis=2)
        samples = (weights @ diff.sum(axis=1, dtype=np.int32).T) * (100 / (len(ids) * len(seeds)))
        comparisons[metric] = {
            arm: dict(delta_pp_by_seed=dict(zip(seeds, per_seed[i].tolist())),
                      mean_delta_pp=float(per_seed[i].mean()),
                      seed_sd_pp=float(per_seed[i].std(ddof=1)),
                      conditional_world_interval95_pp=np.quantile(samples[:, i], [.025, .975]).tolist())
            for i, arm in enumerate(BASELINES)}
    return dict(worlds_by_domain=strata, draws=draws, rng_seed=random_seed, cm_dpo_vs=comparisons)


def replay(snapshot):
    snap=read(snapshot)
    root,manifest=ROOT,MANIFEST
    if snap["manifest"]!=MANIFEST:
        from train_s8_5090 import DATA as root, MANIFEST as manifest
        if snap["manifest"]!=manifest:
            from cm_screen_s9 import DATA as root, MANIFEST as manifest
            if snap["manifest"]!=manifest:
                from train_s12_5090 import DATA as root, MANIFEST as manifest
    require(snap["manifest"]==manifest==digest(root/"manifest.json"),"Wrong release")
    inputs=read(root/"manifest.json")["sha256"]
    require(digest(root/"eval.jsonl")==inputs["eval.jsonl"],"Changed held-out data")
    held=list(records(root/"eval.jsonl"))
    require(len(held)==320,"Missing examples")
    masks={"full":range(len(held)),
           "without_weekday_conflicts":[i for i,r in enumerate(held) if not weekday_conflict(r)]}
    for d in ("travel","retail"):
        masks[d]=[i for i,r in enumerate(held) if r["domain"]==d]
    data=defaultdict(dict)
    for name, metrics in snap["evaluations"].items():
        match=re.fullmatch(rf"runs/rtx5090_v1/main/{root.name}/(seed[012])/([a-z0-9_]+)/eval_([a-z0-9_]+)\.json",name)
        require(match, "Unexpected evaluation path")
        seed,folder,arm=match.groups()
        require(arm in (*BASELINES,"cm_dpo") and folder==("cm_dpo" if arm in ("base","sft") else arm)
                and arm not in data[seed],"Unexpected or duplicate arm")
        verify_arm(snapshot,snap["files"],seed,arm,inputs,root.name)
        sha=snap["files"][name]
        require(re.fullmatch("[0-9a-f]{64}",sha),"Invalid hash")
        obj=snapshot.parent/"objects"/sha
        require(digest(obj)==sha,"Changed artifact")
        raw=read(obj)
        rebuilt=score_outputs(held,[r["response"] for r in raw["rows"]])
        require(rebuilt.pop("rows")==raw["rows"] and rebuilt==metrics==raw["metrics"],"Changed scores or IDs")
        data[seed][arm]=outcomes(raw["rows"])
    result={}
    for seed,arms in data.items():
        if "cm_dpo" not in arms:
            continue
        result[seed]={}
        for arm in BASELINES:
            if arm not in arms:
                continue
            result[seed][arm]={k:paired([arms[arm][i] for i in idx],[arms["cm_dpo"][i] for i in idx])
                               for k,idx in masks.items()}
    return dict(snapshot=digest(snapshot),cm_dpo_vs=result,full_panel=full_panel(data))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot",type=Path,required=True)
    print(json.dumps(replay(parser.parse_args().snapshot),indent=2,sort_keys=True))
