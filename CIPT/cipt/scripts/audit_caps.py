"""Paired shared-limit diagnostics. No training, generation or paid calls."""
import argparse
import json
from pathlib import Path

import _bootstrap
from challenge import rule_control,summarize,limited_search
from ciptlib.inference import evaluate_symbolic
from cmdpo.data import read_jsonl
from common.provenance import fingerprint_files
from coupled import build


def gold_controls(path):
    records=read_jsonl(path)
    source=records[:max(1,len(records)//5)]
    kept,stats=build(source)
    ids={r["id"] for r in kept}
    stats["purpose"]="Post-hoc shared-limit diagnostic, gold context, matched worlds, no learned model."
    stats["data"]=fingerprint_files([path])
    for label,rows in (("original_matched",[r for r in source if r["id"] in ids]),("shared_caps",kept)):
        for row in rows:
            row["pred"]={f"c_{k}_{form}":row[f"c_{k}"] for k in "01" for form in ("implicit","explicit")}
            row["pred"].update(c_N_unconstrained_valid=True,c_N_unconstrained=[])
        stats[label]={"rule":summarize(rule_control(rows))["explicit"],
                      "search4":summarize(limited_search(rows,4))["explicit"],
                      "full":evaluate_symbolic(rows,"gold")["forms"]["explicit"]}
    return stats


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def paired(base,stress,data):
    def index(folder,file,ids):
        rows=read(folder/file)
        rows=rows["rows"] if isinstance(rows,dict) else rows
        scores={(r["id"],r["which"]):r for r in rows if r["id"] in ids and r["form"]=="implicit"}
        if set(scores)!={(i,k) for i in ids for k in "01"}:
            raise ValueError("Missing paired rows")
        return scores
    first,second=[read(f/"experiment.identity.json") for f in (base,stress)]
    if first["train"]!=second["train"] or first["compiler"]!=second["compiler"]:
        raise ValueError("Different training data or compiler")
    if first["test"]!=read(data/"experiment.identity.json")["input"][:1] or second["test"]!=fingerprint_files([data/"pairs.jsonl"]):
        raise ValueError("Challenge data mismatch")
    ids={r["id"] for r in read_jsonl(data/"original_matched.jsonl")}
    report={"n_worlds":len(ids),"unit":"implicit requests on identical worlds; verification after generation",
            "reference":first["test"],"stress":second["test"],"results":{}}
    for profile in ("original","rephrased"):
        arms=read(stress/"summary.json")["profiles"][profile]["models"]
        files={"rule_one":Path(profile)/"rule_one.json"}
        for arm,reporting in arms.items():
            if read(base/arm/"experiment.identity.json")!=read(stress/arm/"experiment.identity.json"):
                raise ValueError("Model changed")
            for k in reporting:
                if k.isdigit():
                    files[f"{arm}@{k}"]=Path(arm)/profile/f"generated_{k}.json"
        result={}
        for arm,file in files.items():
            before,after=[index(f,file,ids) for f in (base,stress)]
            result[arm]={"n":len(before),"original_success":sum(r["success"] for r in before.values()),
                         "coupled_success":sum(r["success"] for r in after.values()),
                         "lost":sum(r["success"] and not after[key]["success"] for key,r in before.items()),
                         "gained":sum(not r["success"] and after[key]["success"] for key,r in before.items())}
        report["results"][profile]=result
    return report


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--gold-pairs",type=Path)
    ap.add_argument("--original",type=Path)
    ap.add_argument("--stress",type=Path)
    ap.add_argument("--data",type=Path)
    ap.add_argument("--out",type=Path,required=True)
    a=ap.parse_args()
    if not a.gold_pairs and not (a.original and a.stress and a.data):
        ap.error("Supply --gold-pairs or --original, --stress and --data")
    stats=gold_controls(a.gold_pairs) if a.gold_pairs else paired(a.original,a.stress,a.data)
    a.out.parent.mkdir(exist_ok=True,parents=True)
    a.out.write_text(json.dumps(stats,indent=2)+"\n",encoding="utf8",newline="\n")
    print(a.out)
