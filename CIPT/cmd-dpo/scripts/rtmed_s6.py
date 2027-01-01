"""Final bounded supplement. Reuse S3 travel and S5 shopping on disjoint worlds."""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import time

import rtmed_s5 as s5
from rtmed_s5 import s4, s3, s2, s1, rt

ROOT = rt.ROOT.with_name("rtmed5090_s6")
PARENTS = (*s5.PARENTS, s5.ROOT)
START = 32700000
LIMITS = {"travel":1493,"retail":806}
S4_REPORT = "9601772f000b1f461d768498f5fb4ed762890efb51d657a787a420a7fd05207b"
S4_EVIDENCE = "40006edff173ee0b1b5618a13f9143c59e0c0cf3c7a6af5d15492950fba69715"
S4_KEPT = {"travel":547,"retail":371}


def augment(prompt,system):
    if not system or system.startswith("Original request:"):
        shopping = '"domain": "retail"' in (system or prompt)
    else:
        shopping = "retail product recommendation assistant" in (system if "FORMAT CONTRACT:" in system else prompt)
    return (s5 if shopping else s3).augment(prompt,system)


def inputs(row):
    return [list(augment(c["prompt"], c["system"])) for c in row.get("calls", [])]


def replay(row,d,seed):
    original = rt.original.replay(row,d,seed,rt.Client())
    rt.check(row["inference_inputs"] == inputs(original), "Changed inputs")
    return original


def check_budget(one,two,three,four,five):
    parent_limits = s5.check_budget(one,two,three,four)
    rt.check(hashlib.sha256(json.dumps(four,sort_keys=True).encode()).hexdigest()==S4_EVIDENCE,"Changed S4 evidence")
    rt.check({d:sum(c.values()) for d,c in five["counts"].items()}==parent_limits,"S5 incomplete")
    limits = {}
    for d,n in LIMITS.items():
        consumed = s1.SPENT[d]+s2.LOCAL_CAP+sum(sum(x["counts"].get(d,{}).values())
                                               for x in (one,two,three,four,five))
        rt.check(consumed+n==rt.CAP[d],"Final candidate ceiling")
        # Skip when the verified S4 prefix plus all S5 acceptances might cover the domain.
        accepted = five["counts"][d].get("accepted",0)
        rt.check(accepted>0, "S5 zero yield")
        limits[d] = n if S4_KEPT[d]+accepted < rt.QUOTAS[d] else 0
    return limits


def identity(base,parent_sha,limits):
    info = s5.identity(base,parent_sha,limits)
    file = Path(__file__)
    info["code"].append(dict(name=file.name,sha256=hashlib.sha256(file.read_bytes().replace(b"\r\n",b"\n")).hexdigest()))
    info.update(protocol="dual_s6",start=START,s4_report=S4_REPORT)
    return info


def schedule(counts,limits):
    return [(d,START+seed-s4.START) for d,seed in s4.schedule(counts,limits)]


def check_stop():
    s5.check_stop()
    rt.check_stop(ROOT)


def run():
    from transformers import AutoTokenizer
    check_stop()
    rt.check(not any((ROOT/k).exists() for k in ("complete.json","skipped.json")), "Already finished")
    rt.check(s3.sha(rt.ROOT/"selection.json")==s1.PARENT, "Wrong selection")
    for src in PARENTS[1:]:
        rt.check((src/"run.rc").read_text().strip()=="0", "Parent failed")
    parents = [rt.read(src/"complete.json") for src in PARENTS[1:]]
    limits = check_budget(*parents)
    if not any(limits.values()):
        rt.write(ROOT/"skipped.json",dict(reason="check_gap"))
        return
    hashes = [s3.sha(src/"complete.json") for src in PARENTS[1:]]
    base = rt.identity()
    rt.check(base==rt.read(rt.ROOT/"experiment.identity.json"), "Environment changed")
    parent_limits=s5.check_budget(*parents[:4])
    rt.check(s5.identity(base,hashes[:4],parent_limits)==rt.read(s5.ROOT/"experiment.identity.json"),"Changed S5 identity")
    for d,n in parent_limits.items():
        for i in range(n):
            key=f"raw/{d}/{i:07d}.json"
            rt.check(s3.sha(s5.ROOT/key)==parents[4]["files"][key],"S5 evidence changed")
    s1.bind_run(ROOT,identity(base,hashes,limits))
    os.environ["TONGYI_JUDGE_CACHE"] = str(ROOT/"dialogues.sqlite3")
    tok = AutoTokenizer.from_pretrained(rt.MODEL,local_files_only=True)
    usage, files = Counter(), {}
    counts = {d:Counter() for d in limits}

    def account(path,d):
        i = sum(counts[d].values())
        rt.check(path.name==f"{i:07d}.json" and i<limits[d], "Unexpected world")
        raw = path.read_bytes()
        row = replay(json.loads(raw),d,START+i)
        counts[d][s1.status(row,tok)] += 1
        files[path.relative_to(ROOT).as_posix()] = hashlib.sha256(raw).hexdigest()

    for d in limits:
        folder = ROOT/"raw"/d
        folder.mkdir(parents=True,exist_ok=True)
        for path in sorted(folder.glob("*.json")):
            account(path,d)
    engine,start = None,time.monotonic()
    while True:
        check_stop()
        state = dict(counts=counts,seconds=round(time.monotonic()-start,2),usage=usage)
        rt.write(ROOT/"progress.json",state)
        print(json.dumps(state),flush=True)
        jobs = schedule(counts,limits)
        if not jobs:
            rt.write(ROOT/"complete.json",dict(state,files=files))
            return
        for d,c in counts.items():
            rt.check(sum(c.values())<192 or c["accepted"],"Zero yield: "+d)
        if engine is None:
            engine = rt.build_generator(tok,usage)

        def generate(reqs):
            batch = []
            for p,n,s in reqs:
                q,sys = augment(p,s)
                batch.append((q,n,sys))
            return engine(batch)

        for (d,seed),row in zip(jobs,rt.batch(jobs,generate),strict=True):
            path = ROOT/"raw"/d/f"{seed-START:07d}.json"
            rt.check(not path.exists(),"Would overwrite")
            row["inference_inputs"] = inputs(row)
            rt.write(path,row)
            account(path,d)


if __name__=="__main__":
    from filelock import FileLock
    ROOT.mkdir(exist_ok=True,parents=True)
    with FileLock(str(ROOT/"generator.lock"),timeout=0):
        run()
