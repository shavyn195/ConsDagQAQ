"""S7 review with a third, non-overlapping local travel stream.

Keep the original signed collector unmodified. Reuse its pinned SSH collection,
base pool and streams. The trial and review loops retain the original protocol.
"""
import argparse
from collections import Counter
from getpass import getpass
import hashlib
import json
from pathlib import Path
import time

from filelock import FileLock
import collect_s7 as prior
from collect_s7 import (ROOT, a, check, check_lengths, digest, files_for, gen,
                        link, load_overlays, previous, read, records)
import rtmed_s7_travel as travel

ORIGINAL="c3a235d3ba78a5b294cbf466fdb9d0c22c651988faf3eedf9f7f6f8dc3bbcbb0"


def extend(path):
    mark=read(path)
    check("travel_local" not in mark and path.parent.resolve()==ROOT.resolve(),"Not an original S7 snapshot")
    mark.update(base_snapshot=path.name,base_digest=digest(path),
                travel_local=read(travel.ROOT/"progress.json"),
                travel_identity=read(travel.ROOT/"experiment.identity.json"))
    extended=ROOT/f"dual-{time.time_ns()}.json"
    a.rev.save(extended,mark)
    print("Dual snapshot",extended,flush=True)
    return extended


def streams(mark):
    check(digest(Path(prior.__file__))==ORIGINAL,"Changed original collector")
    base=mark["base_snapshot"]
    check(base.startswith("snapshot-") and Path(base).name==base,"Unexpected snapshot name")
    path=ROOT/base
    check(digest(path)==mark["base_digest"] and
          read(path)=={k:v for k,v in mark.items() if k not in
                      ("base_snapshot","base_digest","travel_local","travel_identity")},"Changed server boundary")
    check(mark["local"]==read(gen.LOCAL/"complete.json"),"Incomplete retail stream")
    check(mark["travel_identity"]==travel.identity(),"Changed local travel identity")
    check(bool(mark["travel_local"]["files"]),"Missing local travel samples")
    yield from prior.streams(mark)
    yield "4060_travel_s7",travel.ROOT,mark["travel_local"],travel.START,{"travel":travel.LIMIT},travel.replay


def trial(mark,tok,patches,blocked,dest):
    decisions,keep,inbox=[],[],[]
    seen=set(blocked)
    used=set()
    for name,folder,state,start,limits,replay in streams(mark):
        files=files_for(state["counts"],limits)
        check(set(files)==set(state["files"]),"Noncontiguous files")
        actual={d:Counter() for d in limits}
        for key in files:
            _,d,index=key.split("/")
            seed=start+int(index.split(".")[0])
            buf=(folder/key).read_bytes()
            check(hashlib.sha256(buf).hexdigest()==state["files"][key],"Raw content changed")
            row=replay(json.loads(buf),d,seed)
            status=gen.s1.status(row,tok)
            actual[d][status]+=1
            if status!="accepted":
                continue
            pid=row["pair"]["id"]
            item=dict(id=pid,domain=d,source=name,seed=seed,raw_sha256=a.edits.signature(row["pair"],row["sft"]))
            decisions.append(item)
            try:
                try:
                    p,t=a.candidate(row,tok,{},item)
                    pending=False
                except a.repair.Unresolved:
                    if "pending" not in item:
                        raise
                    req=item.pop("pending")
                    p,t=req["pair"],req["winner"]
                    pending=True
                    if d=="retail":
                        plan=a.rev.parse(p["chosen"]["text"],d)
                        a.repair.require(not a.edits.redundant_keys(plan,a.rev.world(d,seed)),"redundant_product")
                candidate=a.edits.signature(p,t)
                if pid in patches:
                    patch=patches[pid]
                    p,t=a.edits.edit(p,t,patch)
                    check(not a.edits.validate(p,t,row,tok),"Redundant product")
                    used.add(pid)
                    item["patch"]=patch
                else:
                    inbox.append(dict(pair_id=pid,domain=d,seed=seed,query=p["query"],prefs=p["prefs"],
                               profile=p["profile"],pending=pending,candidate_sha256=candidate))
                    a.repair.require(not pending,"request_review")
                sig=a.rev.signatures(p)
                a.repair.require(not sig & seen,"overlap")
                check_lengths(tok,a.data.prompt_ids(tok,p["system_prompt"],p["query"]),
                              [p["chosen"]["text"],p["rejected"]["text"],t["target_with_trace"]],a.rev.LIMIT)
                seen.update(sig)
                keep.append((p,t))
                item.update(status="derived",derived_sha256=a.edits.signature(p,t))
            except a.repair.Unresolved as exc:
                item["status"]=str(exc)
        check(actual==state["counts"],"Counts changed")
    check(used==set(patches),"Unbound request edits")
    dest.mkdir()
    for key,rows in (("pairs",[p for p,t in keep]),("sft",[t for p,t in keep]),("ledger",decisions),("inbox",inbox)):
        a.data.write_jsonl(dest/(key+".jsonl"),rows)
    added=Counter(p["domain"] for p,t in keep)
    return dict(review_only=True,raw=len(decisions),added=added,
                remaining={d:max(0,n-added[d]) for d,n in gen.GAPS.items()},
                counts=Counter(r["source"]+"/"+r["domain"]+"/"+r["status"] for r in decisions),
                sha256={p.name:digest(p) for p in sorted(dest.glob("*.jsonl"))})


def review(path,sheets):
    from transformers import AutoTokenizer
    from common.device_config import load_device_config
    a.data.set_chat_kwargs(load_device_config("rtx5090"))
    tok=AutoTokenizer.from_pretrained(a.rev.stream.TOK,local_files_only=True)
    mark=read(path)
    rows,held=previous()
    other=list(records(a.OTHER_EVAL))
    check(len(other)==320 and held==list(a.rev.eval_rows(a.START)),"Holdout changed")
    blocked=set().union(*(a.rev.signatures(p) for p in [p for p,t in rows]+held+other))
    edits,hashes=load_overlays(sheets)
    dest=ROOT/f"combined-{time.time_ns()}"
    dest.mkdir()
    for side in ("first","repeat"):
        result=trial(mark,tok,edits,blocked,dest/side)
        result.update(snapshot=path.name,boundary=digest(path),edits=hashes,reviewer=digest(Path(__file__)))
        a.rev.save(dest/side/"report.json",result)
    check(digest(dest/"first/report.json")==digest(dest/"repeat/report.json"),"Replay divergence")
    a.rev.save(dest/"verified.json",dict(report=digest(dest/"first/report.json"),review_only=True))
    print("Verified",dest,"added",result["added"],"remaining",result["remaining"],flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--offline",type=Path)
    parser.add_argument("--sheet",action="append",default=[],type=Path)
    for name in ("host","instance","known-hosts"):
        parser.add_argument("--"+name)
    parser.add_argument("--port",type=int)
    args=parser.parse_args()
    ROOT.mkdir(exist_ok=True,parents=True)
    with FileLock(str(ROOT/"watch.lock"),timeout=0):
        path=args.offline
        if not path:
            check(all([args.host,args.instance,args.known_hosts,args.port]),"Missing server")
            with link.connection(args,getpass("SSH password: ")) as (client,sftp):
                path=extend(prior.collect(client,sftp))
        review(path,args.sheet)
