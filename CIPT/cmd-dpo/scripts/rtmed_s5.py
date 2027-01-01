"""S5: index all catalog features and emphasize overnight consistency, without an answer oracle."""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import time

import rtmed_s4 as s4
from rtmed_s4 import s3, s2, s1, rt

ROOT = rt.ROOT.with_name("rtmed5090_s5")
PARENTS = (*s4.PARENTS,s4.ROOT)
START = 32600000
LIMITS = {"travel":1440,"retail":1200}


def feature_index(text):
    raw = text.split(s4.DB,1)[1].split("\n",1)[0]
    products = json.loads(raw)["products"]
    index = {}
    for key,product in products.items():
        for feature in product["features"]:
            index.setdefault(feature,[]).append(key)
    return json.dumps(index,sort_keys=True,separators=(",",":"))


def augment(prompt,system):
    draft = bool(system and "FORMAT CONTRACT:" in system)
    if not system or system.startswith("Original request:"):
        p,s = s4.augment(prompt,system)
        style = ("Start with your most important interest.", "Ask politely for help deciding.",
                 "Use a conversational tone.", "Mention affordability at the beginning.",
                 "Ask a short question.", "State what you need before asking for advice.")
        return p+" "+style[int(hashlib.sha256((system or prompt).encode()).hexdigest()[:8],16)%len(style)],s
    if "retail product recommendation assistant" in (system if draft else prompt):
        if draft:
            return s4.augment(prompt,system)
        p,s = s4.augment(prompt,system)
        return p,s+(
            " Check the remaining budget after the prices of unchanged products. "
            "Brand and store are optional. A feature counts only if a selected key occurs under it. "
            "Index of every catalogue feature, including irrelevant features: "+feature_index(prompt))
    rt.check("travel planning assistant" in (system if draft else prompt),"Unexpected domain")
    overnight = (" A hotel belongs to the night AFTER a day's last timed stop. It must be in the city of "
                 "that last stop. Keep day indices within the stated dates. Use no time fields for hotels. "
                 "The homebound flight must be the final item. Each visited city needs a real stay or visit.")
    if draft:
        return prompt,system+overnight+(
            " Keep the plan economical. Flights, activities and restaurants need start_time and end_time "
            "in HH:MM. List items by day in chronological order. One hotel on every night away.")
    return prompt,system+overnight+(
        " Keep each correctly scheduled item intact. For missing destinations consider a short ground "
        "excursion using the travel matrix. A flight is optional between cities reachable by ground. "
        "Count distinct non-home cities. Confirm every timed item's duration. Allow enough time "
        "before takeoff for the transfer to the flight destination, in addition to its duration. "
        "For a short gap, move the preceding activity earlier or move the flight later, preserving "
        "duration. Respect midnight and the last return day. Prefer time corrections to changing keys.")


def inputs(row):
    return [list(augment(c["prompt"], c["system"])) for c in row.get("calls", [])]


def replay(row,d,seed):
    original = rt.original.replay(row,d,seed,rt.Client())
    rt.check(row["inference_inputs"] == inputs(original), "Changed inputs")
    return original


def check_budget(one,two,three,four):
    parent_limits = s4.check_budget(one,two,three)
    rt.check({d:sum(c.values()) for d,c in four["counts"].items()}==parent_limits, "S4 incomplete")
    for d in LIMITS:
        consumed = s1.SPENT[d]+s1.LIMITS[d]+s2.LOCAL_CAP+(s3.LIMIT if d=="travel" else s2.LIMIT)
        rt.check(consumed+parent_limits[d]+LIMITS[d]<=rt.CAP[d],"Candidate ceiling")
    return {d:LIMITS[d] if s2.LOCAL_CAP+sum(x["counts"].get(d,{}).get("accepted",0)
            for x in (one,two,three,four)) < s4.GAPS[d] else 0 for d in LIMITS}


def identity(base,parent_sha,limits):
    info = s4.identity(base,parent_sha,limits)
    file = Path(__file__)
    info["code"].append(dict(name=file.name,sha256=hashlib.sha256(file.read_bytes().replace(b"\r\n",b"\n")).hexdigest()))
    info.update(protocol="dual_s5",start=START)
    return info


def schedule(counts,limits):
    return [(d,START+seed-s4.START) for d,seed in s4.schedule(counts,limits)]


def check_stop():
    s3.check_stop()
    rt.check_stop(s4.ROOT)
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
    parent_limits=s4.check_budget(*parents[:3])
    rt.check(s4.identity(base,hashes[:3],parent_limits)==rt.read(s4.ROOT/"experiment.identity.json"),"Changed S4 identity")
    for d,n in parent_limits.items():
        for i in range(n):
            key=f"raw/{d}/{i:07d}.json"
            rt.check(s3.sha(s4.ROOT/key)==parents[3]["files"][key],"S4 evidence changed")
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
