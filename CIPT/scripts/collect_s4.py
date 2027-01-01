"""Collect S4 and replay it with the complete S1-S3 evidence and signed request edits."""
import argparse
from collections import Counter
from getpass import getpass
import hashlib
import json
from pathlib import Path
import time

from filelock import FileLock
import collect_travel_s3 as prior
from collect_travel_s3 import audit, check, link, report, sw
import rtmed_s4 as gen

ROOT = link.INBOX/"s4"
REMOTE = link.BASE+"/"+gen.ROOT.as_posix()
SHEET = link.INBOX/"individual-s12.tsv"


def collect(client,sftp):
    done = link.fetch(sftp,REMOTE+"/complete.json")
    if not done:
        for key in ("PAUSE","skipped.json","run.rc"):
            try:
                sftp.stat(REMOTE+"/"+key)
            except FileNotFoundError:
                continue
            if key=="run.rc" and link.fetch(sftp,REMOTE+"/complete.json"):
                return False
            raise RuntimeError("Check S4 status: "+key)
        return False
    parents = [link.command(client,f"cat {link.BASE}/{p.as_posix()}/complete.json") for p in gen.PARENTS[1:]]
    limits = gen.check_budget(*map(json.loads,parents))
    check(set(done["files"])=={f"raw/{d}/{i:07d}.json" for d,n in limits.items() for i in range(n)},
          "Incomplete S4 worlds")
    info = link.command(client,"cat "+REMOTE+"/experiment.identity.json")
    hashes = [hashlib.sha256(b).hexdigest() for b in parents]
    check(json.loads(info)==gen.identity(link.read(link.INBOX/"preflight.json"),hashes,limits),"Changed S4 identity")
    dest = ROOT/"remote"
    if not dest.exists():
        stage = ROOT/"incoming"
        stage.mkdir(exist_ok=True)
        _,stream,_ = client.exec_command("cd "+REMOTE+" && tar czf - experiment.identity.json raw",timeout=300)
        link.safe_extract(stream,stage,dict(raw_sha256=done["files"],identity_sha256=hashlib.sha256(info).hexdigest()))
        check(stream.channel.recv_exit_status()==0,"Incomplete S4 archive")
        link.write(stage/"complete.json",done)
        for i,b in enumerate(parents,1):
            (stage/f"s{i}.json").write_bytes(b)
        stage.rename(dest)
    check(link.read(dest/"complete.json")==done and (dest/"experiment.identity.json").read_bytes()==info,
          "S4 evidence changed")
    return True


def sources():
    yield from prior.sources()
    dest = ROOT/"remote"
    parents = [dest/f"s{i}.json" for i in range(1,4)]
    for path,folder in zip(parents,(sw.ROOT,prior.S2,prior.ROOT/"remote"),strict=True):
        check(link.read(path)==link.read(folder/"complete.json"),"Changed earlier batch")
    limits = gen.check_budget(*map(link.read,parents))
    check(link.read(dest/"experiment.identity.json")==gen.identity(link.read(link.INBOX/"preflight.json"),
          [report.digest(p) for p in parents],limits),"Changed S4 inputs")
    state = link.read(dest/"complete.json")
    check({d:sum(c.values()) for d,c in state["counts"].items()}==limits,"Incomplete S4 counts")
    yield "5090_s4",dest,state,gen.START,gen.replay


def verify(streams,edits,blocked,tok,path):
    logs,pairs,targets,seen,used = [],[],[],set(),set()
    for name,folder,evidence,start,replay in streams:
        for domain,counts in evidence["counts"].items():
            observed = Counter()
            for i in range(sum(counts.values())):
                key = f"raw/{domain}/{i:07d}.json"
                data = (folder/key).read_bytes()
                check(hashlib.sha256(data).hexdigest()==evidence["files"][key], "Changed "+name+"/"+key)
                row = replay(json.loads(data),domain,start+i)
                status = gen.s1.status(row,tok)
                observed[status] += 1
                if status != "accepted":
                    continue
                item = dict(id=row["pair"]["id"], domain=domain, seed=start+i, source=name,
                            raw_sha256=audit.edits.signature(row["pair"],row["sft"]))
                try:
                    pair,target = audit.candidate(row,tok,edits,item)
                    if "patch" in item:
                        used.add(item["id"])
                    sig = audit.rev.signatures(pair)
                    audit.repair.require(not sig & (seen | blocked),"overlap")
                    seen.update(sig)
                    pairs.append(pair)
                    targets.append(target)
                    item.update(status="derived",derived_sha256=audit.edits.signature(pair,target))
                except audit.repair.Unresolved as exc:
                    item["status"] = str(exc)
                logs.append(item)
            check(observed==Counter(counts),"Progress mismatch "+name+"/"+domain)
    check(used==set(edits),"Unbound edit")
    for key,rows in (("ledger",logs),("pairs",pairs),("sft",targets)):
        audit.data.write_jsonl(path/(key+".jsonl"),rows)
    return logs,pairs


def review(extra):
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(audit.rev.stream.TOK,local_files_only=True)
    report.verify_files(sw.PARENT)
    parent = link.read(sw.PARENT/"verified.json")["report"]
    check(parent=="21977e3a7ba80b50b073e22a47a4aada30e836483ba17fe71ce32ce2f9a6c4dd","Different joint audit")
    check(report.digest(SHEET)=="5696b23d65924ff36d640a2186100687250551b31f34a27f60102004c507ec90","Different S12 sheet")
    previous = list(report.records(sw.PARENT/"first/derived/pairs.jsonl"))
    held = list(audit.rev.eval_rows(audit.START))+list(report.records(audit.OTHER_EVAL))
    blocked = set().union(*(audit.rev.signatures(p) for p in previous+held))
    streams = list(sources())
    edits,sheets = prior.patches([SHEET,*extra])
    out = ROOT/f"combined-{time.time_ns()}"
    out.mkdir()
    audit.rev.save(out/"boundary.json",dict(parent=parent,sheets=sheets,reviewer=report.digest(Path(__file__)),
                   sources={name:evidence for name,_,evidence,_,_ in streams}))
    for trial in ("first","repeat"):
        path = out/trial
        path.mkdir()
        logs,pairs = verify(streams,edits,blocked,tok,path)
        audit.rev.save(path/"report.json",dict(review_only=True,raw=len(logs),kept=len(pairs),
                  by_domain=Counter(p["domain"] for p in pairs),
                  cumulative=Counter(p["domain"] for p in previous+pairs),
                  counts=Counter(r["source"]+"/"+r["domain"]+"/"+r["status"] for r in logs),
                  boundary=report.digest(out/"boundary.json"),
                  sha256={p.name:report.digest(p) for p in sorted(path.glob("*.jsonl"))}))
    check(report.digest(out/"first/report.json")==report.digest(out/"repeat/report.json"),"Replay changed")
    audit.rev.save(out/"verified.json",dict(report=report.digest(out/"first/report.json"),review_only=True))
    print("Verified",out,len(pairs),flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--sheet",action="append",default=[],type=Path)
    for name in ("host","instance","known-hosts"):
        parser.add_argument("--"+name)
    parser.add_argument("--port",type=int)
    args = parser.parse_args()
    ROOT.mkdir(parents=True,exist_ok=True)
    with FileLock(str(ROOT/"watch.lock"),timeout=0):
        if not args.offline:
            check(all([args.host,args.port,args.known_hosts,args.instance]),"Missing connection arguments")
            password=getpass("SSH password: ")
            for _ in range(150):
                with link.connection(args,password) as (client,sftp):
                    if collect(client,sftp):
                        break
                time.sleep(75)
            else:
                raise TimeoutError("S4 completion not observed")
        review(args.sheet)
