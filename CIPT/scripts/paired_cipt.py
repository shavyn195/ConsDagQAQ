"""Pair by world, keep views together, and report individual training seeds."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"cipt"), str(ROOT/"cmd-dpo")]


def check_generated(records, rows):
    """Replay accepted scripts and preserve failures in all diagnostic denominators."""
    from ciptlib.edits import apply_edits, parse_script
    from ciptlib.pairs import load_world
    from ciptlib.paired_metrics import paired_decisions
    from ciptlib.world import feasible
    by_id = {r["id"]:r for r in records}
    expected = {(gid,form,k) for gid in by_id for form in ("explicit","implicit","unconstrained")
                for k in (("0",) if form=="unconstrained" else ("0","1"))}
    if (len(records)!=len(by_id) or len(rows)!=len(expected)
            or {(r["id"],r["form"],r["which"]) for r in rows}!=expected):
        raise ValueError("Incomplete held-out generated views")
    result = {}
    for row in rows:
        gid = row["id"]
        r = by_id[gid]
        if (r["kind"],r["reversal"]) != (row["kind"],row["reversal"]):
            raise ValueError("Wrong held-out labels")
        if row["accepted"]:
            w = load_world(r)
            script = row["script"]
            workflow = apply_edits(w,r["baseline"],script)
            if (workflow!=row["workflow"] or len(script)!=row["edit_cost"]
                    or not any(matches_script(text,script,parse_script) for text in row["generated"])):
                raise ValueError("Generated script mismatch")
            gold = [] if row["form"]=="unconstrained" else r["c_"+row["which"]]
            if bool(feasible(w,workflow,gold))!=row["success"]:
                raise ValueError("Gold success mismatch")
        elif row["success"]:
            raise ValueError("Rejected output counted as success")
        if row["form"]=="unconstrained":
            result[gid] = dict(unconstrained_success=int(row["success"]),
                               unconstrained_preserved=int(row["success"] and row["edit_cost"]==0),
                               unconstrained_overedit=int(row["success"] and row["edit_cost"]>0))
    for form in ("explicit","implicit"):
        for gid,values in paired_decisions(records,rows,form).items():
            for metric in ("minimum_reversal","reversal","minimum"):
                result[gid][form+"_"+metric] = int(values[metric])
    return result


def matches_script(text,script,parse):
    try:
        return parse(text)==script
    except (TypeError,ValueError):
        return False


def read_worlds(folder, arm, held=None):
    def read(suffix):
        obj = json.loads((folder / f"{arm}_predicted{suffix}.json").read_text(encoding="utf8"))
        if held is not None and (obj["constraints"]!="predicted" or
                (not suffix and (obj["arm"]!=arm or obj["oracle_fallback"]))):
            raise ValueError("Expected predicted constraints without oracle fallback")
        return obj["rows"]
    out = {}
    generated = read("_generated")
    extra = check_generated(held,generated) if held is not None else {}
    for label, rows in (("preference", read("")), ("generated", generated)):
        for row in rows:
            if row["form"] == "unconstrained":
                continue
            gid = row["id"]
            group = out.setdefault(gid, {"kind": row["kind"], "reversal": row["reversal"]})
            if (group["kind"],group["reversal"]) != (row["kind"],row["reversal"]):
                raise ValueError("World labels changed")
            key = (label, row["form"], row.get("which"))
            if key in group:
                raise ValueError("Duplicate evaluation row")
            group[key] = row
    if not out:
        raise ValueError("Empty evaluation")
    result = {}
    for gid, group in out.items():
        if len(group) != 8:
            raise ValueError(f"Incomplete paired views for {gid}")
        values = {"kind": group["kind"], "reversal":group["reversal"]}
        for form in ("explicit", "implicit"):
            pref = group["preference", form, None]
            gen = [group["generated", form, k] for k in ("0","1")]
            values[form+"_both_preferred"] = int(pref["both"])
            values[form+"_both_generated"] = int(all(row["success"] for row in gen))
            values[form+"_success"] = sum(row["success"] for row in gen)/2
            values[form+"_false_accept"] = sum(row["accepted"] and not row["success"] for row in gen)/2
            values[form+"_nonempty_success"] = sum(row["success"] and row["edit_cost"]>0 for row in gen)/2
        result[gid] = {**values, **extra.get(gid,{})}
    return result


def compare(root, seeds, arm, reference, draws=2000, seed=0, pairs=None):
    if not seeds or len(set(seeds)) != len(seeds) or draws < 1:
        raise ValueError("Invalid seed set or bootstrap size")
    loaded = []
    identity = None
    held = fingerprint = None
    if pairs is not None:
        raw = pairs.read_bytes()
        records = [json.loads(line) for line in raw.splitlines() if line.strip()]
        held = records[:max(1,len(records)//5)]
        fingerprint = [{"name":pairs.name,"sha256":hashlib.sha256(raw).hexdigest()}]
    for s in seeds:
        folder = root / f"seed{s}"
        run = json.loads((folder/"experiment.identity.json").read_text(encoding="utf8"))
        if run["seed"] != s:
            raise ValueError("Training seed mismatch")
        if fingerprint is not None and run["data"]!=fingerprint:
            raise ValueError("Training pairs fingerprint mismatch")
        for name in (arm,reference):
            rows = read_worlds(folder / "eval", name, held)
            current = (run["data"], sorted((gid,r["kind"],r["reversal"]) for gid,r in rows.items()))
            if identity is not None and current != identity:
                raise ValueError("Mismatched data or world IDs")
            identity = current
            loaded.append(rows)
    ids = sorted(loaded[0])
    metrics = sorted(set(loaded[0][ids[0]]) - {"kind","reversal"})
    values = np.array([[[r[i][m] for m in metrics] for i in ids] for r in loaded], dtype=float)
    values = values.reshape(len(seeds), 2, len(ids), len(metrics))
    deltas = values[:,0] - values[:,1]
    mean_delta = deltas.mean(axis=0)
    strata = {}
    for j,i in enumerate(ids):
        strata.setdefault(loaded[0][i]["kind"],[]).append(j)
    rng = np.random.default_rng(seed)
    boot = np.zeros((draws, len(metrics)))
    for idx in strata.values():
        for first in range(0,draws,100):
            n = min(100,draws-first)
            take = rng.choice(idx,size=(n,len(idx)))
            boot[first:first+n] += mean_delta[take].sum(axis=1)/len(ids)
    summary = {m:{"mean":float(values[:,0,:,j].mean()), "reference_mean":float(values[:,1,:,j].mean()),
                  "delta_by_seed":deltas[:,:,j].mean(axis=1).tolist(),
                  "delta":float(mean_delta[:,j].mean()),
                  "world_bootstrap_95":np.quantile(boot[:,j],[.025,.975]).tolist(),
                  "delta_by_kind":{k:float(mean_delta[idx,j].mean()) for k,idx in strata.items()}}
               for j,m in enumerate(metrics)}
    return {"arm":arm,"reference":reference,"seeds":seeds,"n_worlds":len(ids),"draws":draws,"bootstrap_seed":seed,
            "verified_pairs":fingerprint,
            "interpretation":"Paired descriptive intervals over worlds, stratified by intervention. "
            "Fixed seeds. No adjustment for multiple comparisons. No inference on seed variation.",
            "metrics":summary}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,default=Path("runs/cipt/compiled_sft_v12/a800/experiment"))
    ap.add_argument("--seeds",nargs="+",type=int,default=[0,1,2])
    ap.add_argument("--arm",default="cipt")
    ap.add_argument("--reference",default="planner_sft")
    ap.add_argument("--pairs",type=Path,help="Original pairs.jsonl for minimum-cost reversal and no-request checks")
    ap.add_argument("--out",type=Path,required=True)
    args = ap.parse_args()
    data = compare(args.root,args.seeds,args.arm,args.reference,pairs=args.pairs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(data,indent=2)+"\n",encoding="utf8")
    print(data["n_worlds"], "worlds", data["metrics"]["implicit_both_generated"])
