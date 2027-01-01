"""Read-only dual RT-MED milestones. Use a separate snapshot per completed prefix."""
import argparse
from getpass import getpass
import hashlib
from pathlib import Path
import shutil
import tarfile
import time

from filelock import FileLock

import rtmed_link as link
import dual_audit as audit
from rtmed5090 import CAP, QUOTAS, check, read, validate_prefix

ROOT = link.INBOX/"milestones"


def boundary(state):
    local = validate_prefix(state["local"])
    total = 0
    for d, quota in QUOTAS.items():
        a, b = local[d], state["remote"][d]
        check(0 <= b["world_trials"] <= CAP[d] - a["world_trials"]
              and b["world_trials"] == sum(b["reasons"].values())
              and b["retained"] == b["reasons"].get("accepted", 0), "Invalid remote counters")
        total += min(quota, a["retained"] + b["retained"])
    return total


def next_threshold():
    n = 370  # checked-03
    for path in sorted(ROOT.glob("prefix-*/verified.json")):
        info = read(path)
        check(info["report"] == audit.sha(path.parent/"first/report.json")
              == audit.sha(path.parent/"repeat/report.json"), "Changed review")
        n = max(n, info["total"])
    return n+200


def paths(state, key):
    return [f"raw/{d}/{i:07d}.json" for d in QUOTAS for i in range(state[key][d]["world_trials"])]


def snapshot(client, sftp, state, dest):
    total = boundary(state)
    check(0 < total < sum(QUOTAS.values()), "Final merge is a separate audit")
    remote_id = link.fetch(sftp, link.REMOTE+"/experiment.identity.json")
    check(remote_id == read(link.INBOX/"preflight.json") and
          remote_id["code"] == audit.fingerprint_files(audit.rt.source_files()), "Changed generator")
    audit.rev.identity(link.LOCAL)
    dest.mkdir(parents=True, exist_ok=False)
    hashes = {"local": {}, "remote": {}}
    for k in hashes:
        for d in QUOTAS:
            (dest/k/"raw"/d).mkdir(parents=True)
    for key in paths(state, "local"):
        shutil.copyfile(link.LOCAL/key, dest/"local"/key)
        hashes["local"][key] = audit.sha(dest/"local"/key)
    # Request only the contiguous completed files named by the published progress record.
    expected = paths(state, "remote")
    parts = [f"printf 'raw/{d}/%07d.json\\n' $(seq 0 {int(state['remote'][d]['world_trials'])-1})"
             for d in QUOTAS if state["remote"][d]["world_trials"]]
    check(parts, "Empty remote prefix")
    cmd = f"cd {link.REMOTE} && (" + "; ".join(parts) + ") | tar -czf - --no-recursion -T -"
    _, out, _ = client.exec_command(cmd, timeout=300)
    with tarfile.open(fileobj=out, mode="r|gz") as tar:
        for key, entry in zip(expected, tar, strict=True):
            check(entry.name == key and entry.isfile() and 0 < entry.size <= 4*1024**2, "Wrong member")
            buf = tar.extractfile(entry).read()
            (dest/"remote"/key).write_bytes(buf)
            hashes["remote"][key] = hashlib.sha256(buf).hexdigest()
    check(out.channel.recv_exit_status() == 0, "Transfer failed")
    audit.rev.save(dest/"evidence.json", dict(state=state, remote_identity=remote_id, hashes=hashes))
    print("Snapshot", dest, total, flush=True)


def review(dest, tok, sheets=()):
    evidence = read(dest/"evidence.json")
    state = evidence["state"]
    total = boundary(state)
    for name in ("first", "repeat"):
        stage = dest/name
        stage.mkdir()
        rows, excluded = [], []
        for d, n in QUOTAS.items():
            left, _ = audit.replay_prefix(dest/"local", d, state["local"][d], audit.START,
                                          audit.rev.ReplayOnly(), tok, evidence["hashes"]["local"], excluded=excluded)
            right, _ = audit.replay_prefix(dest/"remote", d, state["remote"][d], audit.rt.START,
                                           audit.rt.Client(), tok, evidence["hashes"]["remote"],
                                           source_version=evidence["remote_identity"]["versions"]["transformers"],
                                           excluded=excluded)
            rows.extend((left+right)[:n])
        check(len(rows) == len({r["pair"]["id"] for r in rows})
              and 0 <= total-len(rows) <= sum(x["source_status"]=="accepted" for x in excluded),
              "Invalid pair count")
        audit.rev.save(stage/"length_review.json", dict(excluded=excluded, source_total=total, eligible=len(rows)))
        audit.reconcile(rows, stage, tok, [Path("cmd-dpo/curation/checked-03.tsv"), *sheets])
    report = audit.sha(dest/"first/report.json")
    check(report == audit.sha(dest/"repeat/report.json"), "Replays differ")
    audit.rev.save(dest/"verified.json", dict(total=total, eligible=len(rows), report=report,
                   evidence=audit.sha(dest/"evidence.json"), review_only=True))
    print("Verified", dest, flush=True)


def main():
    ap = argparse.ArgumentParser()
    for key in ["host", "instance", "known-hosts"]:
        ap.add_argument("--"+key, required=True)
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--watch", action="store_true")
    ap.add_argument("--sheet", type=Path, action="append", default=[])
    args = ap.parse_args()
    password = getpass("SSH password: ")
    ROOT.mkdir(parents=True, exist_ok=True)
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(audit.rev.stream.TOK, local_files_only=True)
    with FileLock(str(ROOT/"reader.lock"), timeout=0):
        while not (link.LOCAL/"PAUSE").exists() and not (link.INBOX/"remote/selection.json").exists():
            threshold = next_threshold()
            if threshold >= sum(QUOTAS.values()):
                break
            if boundary(read(link.INBOX/"progress.json")) >= threshold:
                with link.connection(args, password) as (client, sftp):
                    state = link.fetch(sftp, link.REMOTE+"/progress.json")
                    n = boundary(state)
                    if n >= sum(QUOTAS.values()):
                        break
                    check(n >= threshold, "Remote progress regressed")
                    dest = ROOT/f"prefix-{n:04d}-{time.time_ns()}"
                    snapshot(client, sftp, state, dest)
                review(dest, tok, args.sheet)
            if not args.watch:
                break
            time.sleep(60)


if __name__ == "__main__":
    main()
