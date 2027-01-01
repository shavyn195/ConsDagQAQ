"""Collect S6 and replay it with the complete S1-S5 evidence and signed request edits."""
import argparse
from collections import Counter
from getpass import getpass
import hashlib
import json
from pathlib import Path
import time

from filelock import FileLock
import collect_travel_s3 as prior
import collect_s5 as s5
import collect_s4 as s4
from collect_s4 import verify
from collect_travel_s3 import audit, check, link, report, sw
import rtmed_s6 as gen

ROOT = link.INBOX/"s6"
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
            raise RuntimeError("Check S6 status: "+key)
        return False
    parents = [link.command(client,f"cat {link.BASE}/{p.as_posix()}/complete.json") for p in gen.PARENTS[1:]]
    limits = gen.check_budget(*map(json.loads,parents))
    check(set(done["files"])=={f"raw/{d}/{i:07d}.json" for d,n in limits.items() for i in range(n)},
          "Incomplete S6 worlds")
    info = link.command(client,"cat "+REMOTE+"/experiment.identity.json")
    hashes = [hashlib.sha256(b).hexdigest() for b in parents]
    check(json.loads(info)==gen.identity(link.read(link.INBOX/"preflight.json"),hashes,limits),"Changed S6 identity")
    dest = ROOT/"remote"
    if not dest.exists():
        stage = ROOT/"incoming"
        stage.mkdir(exist_ok=True)
        _,stream,_ = client.exec_command("cd "+REMOTE+" && tar czf - experiment.identity.json raw",timeout=300)
        link.safe_extract(stream,stage,dict(raw_sha256=done["files"],identity_sha256=hashlib.sha256(info).hexdigest()))
        check(stream.channel.recv_exit_status()==0,"Incomplete S6 archive")
        link.write(stage/"complete.json",done)
        for i,b in enumerate(parents,1):
            (stage/f"s{i}.json").write_bytes(b)
        stage.rename(dest)
    check(link.read(dest/"complete.json")==done and (dest/"experiment.identity.json").read_bytes()==info,
          "S6 evidence changed")
    return True


def sources():
    yield from s5.sources()
    dest = ROOT/"remote"
    parents = [dest/f"s{i}.json" for i in range(1,6)]
    for path,folder in zip(parents,(sw.ROOT,prior.S2,prior.ROOT/"remote",s4.ROOT/"remote",s5.ROOT/"remote"),strict=True):
        check(link.read(path)==link.read(folder/"complete.json"),"Changed earlier batch")
    limits = gen.check_budget(*map(link.read,parents))
    check(link.read(dest/"experiment.identity.json")==gen.identity(link.read(link.INBOX/"preflight.json"),
          [report.digest(p) for p in parents],limits),"Changed S6 inputs")
    state = link.read(dest/"complete.json")
    check({d:sum(c.values()) for d,c in state["counts"].items()}==limits,"Incomplete S6 counts")
    yield "5090_s6",dest,state,gen.START,gen.replay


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
    s4_sheet = link.INBOX/"individual-s4.tsv"
    check(report.digest(s4_sheet)=="e994d181dfc37eee97919234a145f11aef0e4c3d2a0a0d836f278f8a9bd273d8","Changed S4 edits")
    frozen = s4.ROOT/"combined-1798794781092903200"
    for trial in ("first","repeat"):
        path = frozen/trial/"report.json"
        check(report.digest(path)==gen.S4_REPORT and link.read(path)["cumulative"]==gen.S4_KEPT,"Changed S4 counts")
    edits,sheets = prior.patches([SHEET,s4_sheet,*extra])
    out = ROOT/f"combined-{time.time_ns()}"
    out.mkdir()
    audit.rev.save(out/"boundary.json",dict(parent=parent,sheets=sheets,reviewer=report.digest(Path(__file__)),
                   shared_verifier=report.digest(Path(s4.__file__)),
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
                raise TimeoutError("S6 completion not observed")
        review(args.sheet)
