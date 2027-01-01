"""Copy completed S1 batches and audit against joint-04 and both holdouts, without model calls."""
import argparse
from collections import Counter
from getpass import getpass
import hashlib
import json
from pathlib import Path
import tarfile
import time

from filelock import FileLock
import rtmed_link as link
from rtmed_link import check, read
import dual_audit as audit
import dual_readout as report
import rtmed_supplement as gen

REMOTE = link.BASE+"/"+gen.ROOT.as_posix()
LOCAL = link.LOCAL.with_name("local4060_s1")
PARENT = link.INBOX/"audits/joint-04"
ROOT = link.INBOX/"s1"
LOCAL_START = 32200000
LOCAL_CAP = 96


def verify_identity(remote):
    base = read(link.INBOX/"preflight.json")
    code = Path(gen.__file__).read_bytes().replace(b"\r\n", b"\n")
    check(remote == dict(protocol="supplement_s1", parent=gen.PARENT, start=gen.START,
                         limits=gen.LIMITS, spent=gen.SPENT, base=base,
                         code=[dict(name="rtmed_supplement.py", sha256=hashlib.sha256(code).hexdigest())]),
          "Changed S1 identity")
    check(report.digest(link.INBOX/"remote/selection.json") == gen.PARENT, "Different selection")
    check(base["code"] == audit.fingerprint_files(audit.rt.source_files()), "Changed generation dependencies")
    check(read(LOCAL/"experiment.identity.json") == dict(audit.rev.identity(link.LOCAL), world_seed=LOCAL_START),
          "Changed 4060 configuration")
    for d in gen.LIMITS:
        check(gen.SPENT[d]+gen.LIMITS[d]+LOCAL_CAP <= gen.rt.CAP[d], "Total budget exceeded")


def transfer(client, sftp, prev):
    identity = link.fetch(sftp, REMOTE+"/experiment.identity.json")
    verify_identity(identity)
    complete = link.fetch(sftp, REMOTE+"/complete.json")
    state = complete or link.fetch(sftp, REMOTE+"/progress.json")
    sizes = {d:sum(state["counts"][d].values()) for d in gen.LIMITS}
    old = prev.get("sizes", dict.fromkeys(sizes, 0))
    expected, parts = [], []
    for d, n in sizes.items():
        check(isinstance(n, int) and 0 <= old[d] <= n <= gen.LIMITS[d], "Bad remote counter")
        if n > old[d]:
            expected.extend(f"raw/{d}/{i:07d}.json" for i in range(old[d], n))
            parts.append(f"printf 'raw/{d}/%07d.json\\n' $(seq {old[d]} {n-1})")
    hashes = dict(prev.get("files", {}))
    if expected:
        cmd = f"cd {REMOTE} && ("+"; ".join(parts)+") | tar -czf - --no-recursion -T -"
        _, out, _ = client.exec_command(cmd, timeout=300)
        with tarfile.open(fileobj=out, mode="r|gz") as tar:
            for name, member in zip(expected, tar, strict=True):
                check(member.isfile() and member.name == name and 0 < member.size < 4*1024**2, "Bad entry")
                data = tar.extractfile(member).read()
                path = ROOT/name
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists():
                    check(path.read_bytes() == data, "Remote evidence changed")
                else:
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(data)
                    tmp.replace(path)
                hashes[name] = hashlib.sha256(data).hexdigest()
        check(out.channel.recv_exit_status() == 0, "Incomplete tar")
    if complete:
        check(hashes == complete["files"] and sizes == gen.LIMITS, "Final hash or count mismatch")
    result = dict(sizes=sizes, files=hashes, identity=identity, counts=state["counts"], finished=bool(complete))
    link.write(ROOT/"transfer.json", result)
    if complete:
        link.write(ROOT/"complete.json", complete)
    return result


def local_evidence():
    files, counts = {}, {}
    for d in gen.LIMITS:
        path = LOCAL/f"{d}.progress.json"
        mark = read(path) if path.exists() else dict(world_trials=0, reasons={})
        check(0 <= mark["world_trials"] <= LOCAL_CAP, "Local budget exceeded")
        counts[d] = mark["reasons"]
        check(sum(counts[d].values()) == mark["world_trials"], "Bad local accounting")
        for i in range(mark["world_trials"]):
            name = f"raw/{d}/{i:07d}.json"
            files[name] = report.digest(LOCAL/name)
    return dict(files=files, counts=counts)


def review(state, local, tok, root):
    check(read(PARENT/"verified.json")["report"] ==
          "21977e3a7ba80b50b073e22a47a4aada30e836483ba17fe71ce32ce2f9a6c4dd", "Unknown parent")
    report.verify_files(PARENT)
    root.mkdir(parents=True)
    audit.rev.save(root/"boundary.json", dict(remote=state, local=local))
    previous = list(report.records(PARENT/"first/derived/pairs.jsonl"))
    holdout = list(audit.rev.eval_rows(audit.START))+list(report.records(audit.OTHER_EVAL))
    blocked = set().union(*(audit.rev.signatures(r) for r in previous+holdout))
    for stage in ("first", "repeat"):
        out = root/stage
        out.mkdir()
        accepted, reasons = [], {}
        for source, folder, evidence, start in (("5090", ROOT, state, gen.START), ("4060", LOCAL, local, LOCAL_START)):
            for d in gen.LIMITS:
                counts = Counter()
                for i in range(sum(evidence["counts"][d].values())):
                    name = f"raw/{d}/{i:07d}.json"
                    data = (folder/name).read_bytes()
                    check(hashlib.sha256(data).hexdigest() == evidence["files"][name], "Changed world")
                    row = (gen.replay(json.loads(data), d, start+i) if source == "5090" else
                           audit.rev.stream.replay(json.loads(data), d, start+i, audit.rev.ReplayOnly()))
                    code = gen.status(row, tok)
                    counts[code] += 1
                    if code == "accepted":
                        accepted.append((source, row))
                check(counts == Counter(evidence["counts"][d]), "Replay mismatch")
        seen, logs, pairs, targets = set(), [], [], []
        for source, row in accepted:
            p = row["pair"]
            key = source+"/"+row["domain"]
            item = dict(id=p["id"], source=source, domain=p["domain"],
                        raw_sha256=audit.edits.signature(p, row["sft"]))
            try:
                pair, target = audit.candidate(row, tok, {}, item)
                sig = audit.rev.signatures(pair)
                audit.repair.require(not sig & (seen | blocked), "overlap")
                seen.update(sig)
                pairs.append(pair)
                targets.append(target)
                item["status"] = "derived"
            except audit.repair.Unresolved as exc:
                item["status"] = str(exc)
            logs.append(item)
            reasons.setdefault(key, Counter())[item["status"]] += 1
        for name, data in (("ledger", logs), ("pairs", pairs), ("sft", targets)):
            audit.data.write_jsonl(out/(name+".jsonl"), data)
        audit.rev.save(out/"report.json", dict(review_only=True, raw=len(accepted), kept=len(pairs),
                       reasons=reasons, boundary=report.digest(root/"boundary.json"),
                       sha256={f.name:report.digest(f) for f in sorted(out.glob("*.jsonl"))}))
    check(report.digest(root/"first/report.json") == report.digest(root/"repeat/report.json"), "Replay changed")
    audit.rev.save(root/"verified.json", dict(report=report.digest(root/"first/report.json"), review_only=True))
    print(root, len(accepted), len(pairs), reasons, flush=True)


def main():
    parser = argparse.ArgumentParser()
    for name in ("host", "instance", "known-hosts"):
        parser.add_argument("--"+name, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    ROOT.mkdir(parents=True, exist_ok=True)
    with FileLock(str(ROOT/"watch.lock"), timeout=0):
        password = getpass("SSH password: ")
        from transformers import AutoTokenizer
        tok = AutoTokenizer.from_pretrained(audit.rev.stream.TOK, local_files_only=True)
        marker = ROOT/"transfer.json"
        state = read(marker) if marker.exists() else {}
        prior = -1
        while True:
            if not state.get("finished"):
                with link.connection(args, password) as (client, sftp):
                    state = transfer(client, sftp, state)
            local = local_evidence()
            count = len(state["files"])
            local_done = (LOCAL/"stats.json").exists() or (LOCAL/"PAUSE").exists()
            if state["finished"] or prior < 0 or count-prior >= 1152:
                if count != prior or local_done:
                    review(state, local, tok, ROOT/f"review-{count}-{time.time_ns()}")
                    prior = count
            if state["finished"] and local_done:
                break
            time.sleep(75)


if __name__ == "__main__":
    main()
