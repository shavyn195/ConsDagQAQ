"""CPU diagnostic of S6 label coverage and loss slopes at policy/reference equality."""
from collections import Counter
import json
import sys
from pathlib import Path

import torch

sys.path.insert(0,str(Path("cmd-dpo").resolve()))
from cmdpo.objective import PAPER, cm_dpo_loss
from dual_readout import digest, read, records, require
from train_s6_5090 import DATA, MANIFEST


def summarize(rows):
    require(bool(rows), "Empty split")
    def vector(xs):
        return torch.tensor(xs,dtype=torch.float64)
    gate = vector([p["hard_ok"] for p in rows])
    c,r = [vector([p[side]["soft"] for p in rows]) for side in ("chosen","rejected")]
    gain = (c-r).clamp_min(0)*gate
    result = dict(n=len(rows),soft_active=int((gain>0).sum()),mean_positive_part=gain.mean().item(),
                  violations=Counter("+".join(sorted(k for k,v in p["rejected"]["verdict"]["hard"].items()
                                                     if not v)) for p in rows))
    def slope(delta,margin,soft):
        zero = torch.zeros_like(delta)
        pc = zero.clone().requires_grad_()
        loss = cm_dpo_loss(pc,zero,zero,zero,delta,c,r,gate,use_margin=margin,use_soft=soft)["loss"]
        return torch.autograd.grad(loss,pc)[0]
    plain = slope(gate,False,False)
    for name,field in (("normalized","delta_v_norm"),("raw","delta_v")):
        delta = vector([p[field] for p in rows])
        require(bool(torch.isfinite(delta).all() and (delta>0).all()), "Invalid severity")
        margin = PAPER["gamma"]*torch.tanh(PAPER["lam"]*delta)
        full = slope(delta,True,True)/plain
        no_soft = slope(delta,True,False)/plain
        require(bool(torch.isfinite(full).all()), "Nonfinite slope")
        result[name] = dict(mean_margin=margin.mean().item(),mean_full_ratio=full.mean().item(),
                            mean_hard_ratio=no_soft.mean().item(),median_full_ratio=full.quantile(.5).item(),
                            p95_full_ratio=full.quantile(.95).item())
    return result


def main():
    require(digest(DATA/"manifest.json")==MANIFEST,"Different release")
    require(digest(DATA/"pairs.jsonl")==read(DATA/"manifest.json")["sha256"]["pairs.jsonl"],"Changed pairs")
    rows=list(records(DATA/"pairs.jsonl"))
    report = {d:summarize([p for p in rows if p["domain"]==d]) for d in ("travel","retail")}
    report["all"] = summarize(rows)
    print(json.dumps(dict(manifest=MANIFEST,parameters=PAPER,results=report,
                          scope="Per-example derivative with respect to chosen sequence log probability, "
                                "relative to plain DPO at equal policy and reference. No model gradients or scores."),
                     sort_keys=True,indent=2))


if __name__=="__main__":
    main()
