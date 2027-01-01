"""Read-only S7 collection and paired replay against the whole signed S6 pool."""
import argparse
from collections import Counter
from getpass import getpass
import hashlib
import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from filelock import FileLock
from collect_s6 import audit as a, link, sw, check
from dual_readout import digest, records, read
from dual_pool_audit import load_overlays, check_lengths
import rtmed_s7 as gen
import rtmed_s7_local as local

ROOT = link.INBOX/"s7"
REMOTE = link.BASE+"/"+gen.ROOT.as_posix()
CACHE = ROOT/"remote"
BASE = link.INBOX/"s6"
S6 = BASE/"combined-1798797956741979400/first"


def files_for(counts,limits):
    check(set(counts)==set(limits),"Unexpected domains")
    files=[]
    for d,n in limits.items():
        check(all(type(v) is int and v>=0 for v in counts[d].values()),"Bad count")
        total=sum(counts[d].values())
        check(total<=n,"Budget exceeded")
        files.extend(f"raw/{d}/{i:07d}.json" for i in range(total))
    return files


def collect(client,sftp):
    final = link.fetch(sftp,REMOTE+"/complete.json")
    state = final or link.fetch(sftp,REMOTE+"/progress.json")
    names = files_for(state["counts"],gen.LIMITS)
    check(len(names)==state["files_count"] and names,"No published prefix")
    info=link.command(client,"cat "+REMOTE+"/experiment.identity.json")
    parents=[]
    for index,path in enumerate((*gen.s6.PARENTS[1:],gen.s6.ROOT),1):
        raw=link.command(client,f"cat {link.BASE}/{path.as_posix()}/complete.json")
        previous=BASE/"remote"/(f"s{index}.json" if index<6 else "complete.json")
        check(json.loads(raw)==read(previous),"Parent changed")
        parents.append(hashlib.sha256(raw).hexdigest())
    check(json.loads(info)==gen.identity(read(link.INBOX/"preflight.json"),parents),"Changed server identity")
    files={}
    for i in range(0,len(names),1000):
        chunk=names[i:i+1000]
        lines=link.command(client,f"cd {REMOTE} && sha256sum -- "+" ".join(chunk)).decode().splitlines()
        for line,key in zip(lines,chunk,strict=True):
            sha,name=line.split()
            check(name==key and re.fullmatch("[a-f0-9]{64}",sha),"Invalid checksum")
            files[key]=sha
    if final:
        check(final["files"]==files,"Changed final output")
    CACHE.mkdir(exist_ok=True)
    missing=[key for key in files if not (CACHE/key).exists()]
    for i in range(0,len(missing),1500):
        chunk=missing[i:i+1500]
        with TemporaryDirectory(dir=ROOT) as tmp:
            _,stream,_=client.exec_command(f"cd {REMOTE} && tar czf - experiment.identity.json "+" ".join(chunk),timeout=300)
            link.safe_extract(stream,Path(tmp),dict(raw_sha256={k:files[k] for k in chunk},
                              identity_sha256=hashlib.sha256(info).hexdigest()))
            check(stream.channel.recv_exit_status()==0,"Archive failed")
            for k in chunk:
                (CACHE/k).parent.mkdir(exist_ok=True,parents=True)
                (Path(tmp)/k).rename(CACHE/k)
    state=dict(state,files=files)
    local_state=read(gen.LOCAL/"progress.json")
    check(read(gen.LOCAL/"experiment.identity.json")==local.identity(),"Unknown local run")
    mark=dict(parent=gen.S6_REPORT,server=state,local=local_state,server_identity=json.loads(info),
              local_identity=local.identity(),parents=parents,server_complete=bool(final))
    path=ROOT/f"snapshot-{time.time_ns()}.json"
    a.rev.save(path,mark)
    print("Snapshot",path,flush=True)
    return path


def previous():
    for side in ("first","repeat"):
        check(digest(BASE/f"review-{side}.json")==gen.S6_REPORT,"Changed S6 pool")
    cert=read(BASE/"review-first.json")
    edits,sigs=load_overlays([link.INBOX/k for k in cert["overlays"]])
    check(sigs==cert["overlays"],"Changed prior edits")
    rows=[]
    for source in (sw.PARENT/"first/derived",S6):
        for p,t in zip(records(source/"pairs.jsonl"),records(source/"sft.jsonl"),strict=True):
            if p["id"] in edits:
                p,t=a.edits.edit(p,t,edits.pop(p["id"]))
            rows.append((p,t))
    held=list(records(sw.PARENT/"first/derived/eval.jsonl"))
    with TemporaryDirectory() as tmp:
        for k,data in (("pairs.jsonl",[p for p,t in rows]),("sft.jsonl",[t for p,t in rows]),("eval.jsonl",held)):
            path=Path(tmp)/k
            a.data.write_jsonl(path,data)
            check(digest(path)==cert["hashes"][k],"Changed S6 content")
    check(not edits and len(rows)==1117 and len(held)==320,"Wrong S6 size")
    return rows,held


def streams(mark):
    check(mark["parent"]==gen.S6_REPORT and mark["server_identity"]==gen.identity(
          read(link.INBOX/"preflight.json"),mark["parents"]),"Changed server")
    check(mark["local_identity"]==local.identity(),"Changed 4060")
    yield "5090_s7",CACHE,mark["server"],gen.START,gen.LIMITS,gen.replay
    yield "4060_s7",gen.LOCAL,mark["local"],gen.LOCAL_START,{"retail":gen.LOCAL_LIMIT},local.replay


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
                path=collect(client,sftp)
        review(path,args.sheet)
