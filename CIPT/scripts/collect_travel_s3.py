"""Retrieve the S3 travel batch. Recheck all supplements with one duplicate index, offline."""
import argparse
from collections import Counter
import csv
from getpass import getpass
import hashlib
import json
from pathlib import Path
import time

from filelock import FileLock
import supplement_watch as sw
from supplement_watch import audit, check, link, report
import rtmed_travel_s3 as gen

ROOT = link.INBOX/"s3"
REMOTE = link.BASE+"/"+gen.ROOT.as_posix()
S2 = link.INBOX/"s2/remote"


def collect(client, sftp):
    done = link.fetch(sftp, REMOTE+"/complete.json")
    if not done:
        for name in ("skipped.json", "PAUSE", "run.rc"):
            try:
                sftp.stat(REMOTE+"/"+name)
            except FileNotFoundError:
                continue
            if name=="run.rc" and link.fetch(sftp, REMOTE+"/complete.json"):
                return False
            raise RuntimeError("Check S3 status: "+name)
        return False
    check(set(done["files"]) == {f"raw/travel/{i:07d}.json" for i in range(gen.LIMIT)}, "S3 file set")
    remote = link.command(client, "cat "+REMOTE+"/experiment.identity.json")
    dest = ROOT/"remote"
    if not dest.exists():
        stage = ROOT/"incoming"
        stage.mkdir(exist_ok=True)
        _, stream, _ = client.exec_command("cd "+REMOTE+" && tar czf - experiment.identity.json raw", timeout=300)
        link.safe_extract(stream, stage, dict(raw_sha256=done["files"], identity_sha256=hashlib.sha256(remote).hexdigest()))
        check(stream.channel.recv_exit_status()==0, "S3 archive incomplete")
        # Preserve the byte-exact parent digests, including server JSON formatting.
        for i, folder in enumerate(gen.PARENTS[1:], 1):
            (stage/f"s{i}.json").write_bytes(link.command(client, f"cat {link.BASE}/{folder.as_posix()}/complete.json"))
        link.write(stage/"complete.json", done)
        stage.rename(dest)
    check(link.read(dest/"complete.json")==done and (dest/"experiment.identity.json").read_bytes()==remote,
          "Changed S3 evidence")
    return True


def sources():
    base = ROOT/"remote"
    parents = [base/f"s{i}.json" for i in (1,2)]
    one, two = map(link.read, parents)
    check(one==link.read(sw.ROOT/"complete.json") and two==link.read(S2/"complete.json"),
          "S1 or S2 inconsistent with S3")
    check(gen.need_more(one,two), "Invalid S3 boundary")
    expected = gen.identity(link.read(link.INBOX/"preflight.json"), [report.digest(p) for p in parents])
    check(link.read(base/"experiment.identity.json")==expected, "Wrong S3 identity")
    state = link.read(sw.ROOT/"transfer.json")
    sw.verify_identity(state["identity"])
    check(state["finished"] and state["files"]==one["files"], "S1 transfer incomplete")
    yield "5090_s1", sw.ROOT, one, gen.s1.START, gen.s1.replay
    yield "4060_s1", sw.LOCAL, sw.local_evidence(), sw.LOCAL_START, lambda r,d,n: audit.rev.stream.replay(
        r,d,n,audit.rev.ReplayOnly())
    yield "5090_s2", S2, two, gen.s2.START, lambda r,d,n: gen.s2.replay(r,n)
    yield "5090_s3", base, link.read(base/"complete.json"), gen.START, lambda r,d,n: gen.replay(r,n)


def patches(extra):
    result, evidence = {}, {}
    for path in [link.INBOX/"individual-s1a.tsv", link.INBOX/"individual-s1b.tsv", *extra]:
        digest = report.digest(path)
        if path.name in ("individual-s1a.tsv","individual-s1b.tsv"):
            tag = path.stem.split("-")[-1]
            check(digest==link.read(sw.ROOT/f"inspected-{tag}.json")["sheet"], "Changed prior review")
        check(path.name not in evidence, "Repeated sheet")
        evidence[path.name] = digest
        with path.open(encoding="utf8") as f:
            for edit in csv.DictReader(f, delimiter="\t"):
                check(edit["pair_id"] not in result, "Repeated edit")
                result[edit["pair_id"]] = edit
    return result, evidence


def review(extra):
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(audit.rev.stream.TOK, local_files_only=True)
    report.verify_files(sw.PARENT)
    parent = link.read(sw.PARENT/"verified.json")["report"]
    check(parent=="21977e3a7ba80b50b073e22a47a4aada30e836483ba17fe71ce32ce2f9a6c4dd", "Wrong joint audit")
    previous = list(report.records(sw.PARENT/"first/derived/pairs.jsonl"))
    held = list(audit.rev.eval_rows(audit.START))+list(report.records(audit.OTHER_EVAL))
    blocked = set().union(*(audit.rev.signatures(p) for p in previous+held))
    streams = list(sources())
    edits, sheets = patches(extra)
    out = ROOT/f"combined-{time.time_ns()}"
    out.mkdir()
    audit.rev.save(out/"boundary.json",dict(parent=parent, sheets=sheets, reviewer=report.digest(Path(__file__)),
                   sources={name:evidence for name,_,evidence,_,_ in streams}))
    for trial in ("first","repeat"):
        path = out/trial
        path.mkdir()
        logs, pairs, targets, seen, used = [], [], [], set(), set()
        for name, folder, evidence, start, replay in streams:
            for domain, counts in evidence["counts"].items():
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
                        pair, target = audit.candidate(row,tok,edits,item)
                        if "patch" in item:
                            used.add(item["id"])
                        sig = audit.rev.signatures(pair)
                        audit.repair.require(not sig & (seen | blocked), "overlap")
                        seen.update(sig)
                        pairs.append(pair)
                        targets.append(target)
                        item.update(status="derived", derived_sha256=audit.edits.signature(pair,target))
                    except audit.repair.Unresolved as exc:
                        item["status"] = str(exc)
                    logs.append(item)
                check(observed==Counter(counts), "Progress mismatch "+name+"/"+domain)
        check(used==set(edits), "Edit did not bind")
        for key, rows in (("ledger",logs), ("pairs",pairs), ("sft",targets)):
            audit.data.write_jsonl(path/(key+".jsonl"),rows)
        audit.rev.save(path/"report.json",dict(review_only=True, raw=len(logs), kept=len(pairs),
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
    args=parser.parse_args()
    ROOT.mkdir(parents=True,exist_ok=True)
    with FileLock(str(ROOT/"watch.lock"),timeout=0):
        if not args.offline:
            check(all([args.host,args.port,args.known_hosts,args.instance]),"Connection arguments missing")
            password=getpass("SSH password: ")
            for _ in range(150):
                with link.connection(args,password) as (client,sftp):
                    if collect(client,sftp):
                        break
                time.sleep(75)
            else:
                raise TimeoutError("S3 completion not observed")
        review(args.sheet)
