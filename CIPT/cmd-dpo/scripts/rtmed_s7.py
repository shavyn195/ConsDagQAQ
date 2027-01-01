"""S7 extends the exhausted S6 pool without changing the S6 ceiling or prompts."""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import time

import rtmed_s6 as s6
from rtmed_s6 import s1, s3, s4, rt, replay, augment, inputs

ROOT = rt.ROOT.with_name("rtmed5090_s7")
LOCAL = ROOT.with_name("local4060_s7")
START, LOCAL_START = 32800000, 32900000
LIMITS = {"travel":15360,"retail":2304}
LOCAL_LIMIT = 512
GAPS = {"travel":308,"retail":175}
S6_REPORT = "74aca37ef0ce4931a5b2034640a7063d8d0256ea460c1bf70336b6c5f5eefee3"
S6_DIGEST = "f3be573844421dbde0bc162d75f45732978b7ffd01644ee25cb0f9b191929b17"
LOG = Path("logs/rtx5090_v1/rtmed_s6_1050")


def identity(base, parent_hashes):
    info = s6.identity(base,parent_hashes,LIMITS)
    info["code"].append(dict(name=Path(__file__).name,sha256=
        hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n",b"\n")).hexdigest()))
    info.update(protocol="dual_s7",start=START,s6_report=S6_REPORT,additional_limits=LIMITS,gaps=GAPS)
    return info


def check_stop():
    s6.check_stop()
    rt.check_stop(ROOT)
    rt.check((LOG/"STOP").exists() and (LOG/"run2.rc").read_text().strip()=="143","Training not paused")


def schedule(counts,closed):
    left={d:n-sum(counts[d].values()) for d,n in LIMITS.items()}
    rt.check(min(left.values())>=0,"Additional limit exceeded")
    batch=[]
    for d,quota in (("retail",16),("travel",96),("retail",96)):
        if d in closed:
            continue
        size=min(quota,left[d],rt.BATCH-len(batch))
        batch.extend((d,START+LIMITS[d]-left[d]+i) for i in range(size))
        left[d]-=size
    return batch


def run():
    from transformers import AutoTokenizer
    check_stop()
    rt.check(not (ROOT/"complete.json").exists(),"Already complete")
    sources=(*s6.PARENTS[1:],s6.ROOT)
    parents=[rt.read(p/"complete.json") for p in sources]
    hashes=[s3.sha(p/"complete.json") for p in sources]
    rt.check(all((p/"run.rc").read_text().strip()=="0" for p in sources),"Previous failure")
    rt.check(hashlib.sha256(json.dumps(parents[-1],sort_keys=True).encode()).hexdigest()==S6_DIGEST,
             "S6 prefix changed")
    base=rt.identity()
    rt.check(base==rt.read(rt.ROOT/"experiment.identity.json"),"Changed runtime")
    limits=s6.check_budget(*parents[:-1])
    rt.check(s6.identity(base,hashes[:-1],limits)==rt.read(s6.ROOT/"experiment.identity.json"),"S6 changed")
    rt.check(limits==s6.LIMITS,"S6 not fully consumed")
    for key,h in parents[-1]["files"].items():
        rt.check(s3.sha(s6.ROOT/key)==h,"S6 raw evidence changed")
    s1.bind_run(ROOT,identity(base,hashes))
    limits=LIMITS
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
        state = dict(counts=counts,files_count=len(files),seconds=round(time.monotonic()-start,2),usage=usage)
        rt.write(ROOT/"progress.json",state)
        print(json.dumps(state),flush=True)
        if files and (len(files) % 960 == 0):
            checkpoint=ROOT/f"prefix-{len(files):06d}.json"
            if not checkpoint.exists():
                rt.write(checkpoint,dict(state,files=files))
        closed = {d for d in limits if (ROOT/(d+".filled")).exists()}
        jobs = schedule(counts,closed)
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
