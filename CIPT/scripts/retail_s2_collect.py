"""Collect a completed S2 once. All outputs are for review, never training."""
import argparse
from collections import Counter
from getpass import getpass
import hashlib
import json
from pathlib import Path
import time

from filelock import FileLock
import supplement_watch as watch
from supplement_watch import audit, check, link, report
import rtmed_retail_s2 as gen

ROOT = link.INBOX/"s2"
REMOTE = link.BASE+"/"+gen.ROOT.as_posix()


def collect(client, sftp):
    done = link.fetch(sftp, REMOTE+"/complete.json")
    if not done:
        for name in ("skipped.json", "run.rc", "PAUSE"):
            try:
                sftp.stat(REMOTE+"/"+name)
            except FileNotFoundError:
                continue
            if name == "run.rc" and link.fetch(sftp, REMOTE+"/complete.json"):
                return False
            raise RuntimeError("Check S2 status: "+name)
        return False
    check(set(done["files"]) == {f"raw/retail/{i:07d}.json" for i in range(gen.LIMIT)}, "Missing final worlds")
    parent = link.command(client, "cat "+watch.REMOTE+"/complete.json")
    check(gen.decide(json.loads(parent)), "No S2 gap")
    identity = link.command(client, "cat "+REMOTE+"/experiment.identity.json")
    code = [dict(name=p.name, sha256=hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest())
            for p in (Path(gen.s1.__file__), Path(gen.__file__))]
    check(json.loads(identity) == dict(protocol="retail_s2", start=gen.START, limit=gen.LIMIT,
           local_cap=watch.LOCAL_CAP, base=link.read(link.INBOX/"preflight.json"),
           parent=hashlib.sha256(parent).hexdigest(), code=code), "S2 identity changed")
    dest = ROOT/"remote"
    if not dest.exists():
        tmp = ROOT/"incoming"
        tmp.mkdir(exist_ok=True)
        _, out, _ = client.exec_command("cd "+REMOTE+" && tar czf - experiment.identity.json raw", timeout=300)
        link.safe_extract(out, tmp, dict(raw_sha256=done["files"], identity_sha256=hashlib.sha256(identity).hexdigest()))
        check(out.channel.recv_exit_status() == 0, "Download error")
        link.write(tmp/"complete.json", done)
        (tmp/"s1_complete.json").write_bytes(parent)
        tmp.rename(dest)
    check(link.read(dest/"complete.json")==done and (dest/"experiment.identity.json").read_bytes()==identity
          and (dest/"s1_complete.json").read_bytes()==parent, "Changed S2 evidence")
    return True


def review():
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(audit.rev.stream.TOK, local_files_only=True)
    base = ROOT/"remote"
    done = link.read(base/"complete.json")
    report.verify_files(watch.PARENT)
    held = list(audit.rev.eval_rows(audit.START))+list(report.records(audit.OTHER_EVAL))
    previous = list(report.records(watch.PARENT/"first/derived/pairs.jsonl"))
    blocked = set().union(*(audit.rev.signatures(p) for p in previous+held))
    out = ROOT/f"review-{time.time_ns()}"
    out.mkdir()
    for trial in ("first", "repeat"):
        path = out/trial
        path.mkdir()
        reasons, logs, pairs, sft, seen = Counter(), [], [], [], set()
        for i in range(gen.LIMIT):
            name = f"raw/retail/{i:07d}.json"
            data = (base/name).read_bytes()
            check(hashlib.sha256(data).hexdigest()==done["files"][name], "Changed S2 file")
            row = gen.replay(json.loads(data), gen.START+i)
            status = gen.s1.status(row, tok)
            reasons[status] += 1
            if status != "accepted":
                continue
            item = dict(id=row["pair"]["id"], seed=row["seed"], source="5090_s2",
                        raw_sha256=audit.edits.signature(row["pair"], row["sft"]))
            try:
                pair, target = audit.candidate(row, tok, {}, item)
                sig = audit.rev.signatures(pair)
                audit.repair.require(not sig & (seen | blocked), "overlap")
                seen.update(sig)
                pairs.append(pair)
                sft.append(target)
                item["status"] = "derived"
            except audit.repair.Unresolved as exc:
                item["status"] = str(exc)
            logs.append(item)
        check(reasons==Counter(done["counts"]["retail"]), "S2 status mismatch")
        for name, rows in (("ledger",logs), ("pairs",pairs), ("sft",sft)):
            audit.data.write_jsonl(path/(name+".jsonl"),rows)
        audit.rev.save(path/"report.json", dict(review_only=True, needs_s1_dedup=True, raw=len(logs),
                       kept=len(pairs), source=report.digest(base/"complete.json"),
                       sha256={p.name:report.digest(p) for p in sorted(path.glob("*.jsonl"))}))
    check(report.digest(out/"first/report.json")==report.digest(out/"repeat/report.json"), "Replay changed")
    audit.rev.save(out/"verified.json", dict(report=report.digest(out/"first/report.json"), review_only=True))
    print("S2 audit",out,len(logs),len(pairs),flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("host", "instance", "known-hosts"):
        parser.add_argument("--"+name, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    with FileLock(str(ROOT/"watch.lock"), timeout=0):
        password = getpass("SSH password: ")
        for _ in range(180):
            with link.connection(args, password) as (client, sftp):
                if collect(client, sftp):
                    break
                if link.fetch(sftp, watch.REMOTE+"/complete.json") is None:
                    try:
                        sftp.stat(watch.REMOTE+"/run.rc")
                    except FileNotFoundError:
                        pass
                    else:
                        raise RuntimeError("S1 ended, check handoff")
            time.sleep(75)
        else:
            raise TimeoutError("S2 completion not observed")
        review()
