"""S4 uses only the public world profile, full catalog, and Qwen's own draft."""
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
import time

import rtmed_travel_s3 as s3
from rtmed_travel_s3 import s2, s1, rt

ROOT = rt.ROOT.with_name("rtmed5090_s4")
PARENTS = (*s3.PARENTS, s3.ROOT)
START = 32500000
LIMITS = {"travel":1248, "retail":1344}
GAPS = {"travel":s3.GAP, "retail":s2.GAP}
DB = "=== GROUND TRUTH DATABASE ===\n"
CAPTIONS = {"duplex":"duplex printing","colour":"colour printing","high-yield":"high-yield cartridges",
            "recyclable":"recyclable cartridges","portable":"portable gaming","offline-play":"offline play",
            "streaming":"streaming","wireless":"wireless connectivity","noise-cancelling":"noise-cancelling audio",
            "microphone":"a microphone"}


def retail_table(text):
    # A reversible projection. No ranking, candidate pruning, constraint result or positive example.
    head, tail = text.split(DB, 1)
    line, rest = tail.split("\n",1)
    kb = json.loads(line)
    fields = ("category","name","price","features","brand","retailer")
    rt.check(set(kb)=={"products","compatibility_graph"}, "Unexpected retail catalog")
    rows = ["key | "+" | ".join(fields)]
    for key, product in kb["products"].items():
        rt.check(set(product)==set(fields), "Unexpected product")
        cells = [key]+[json.dumps(product[k],ensure_ascii=False,separators=(",",":")) for k in fields]
        rt.check(all(" | " not in v for v in cells), "Catalog delimiter")
        rows.append(" | ".join(cells))
    rows.append("compatibility_graph="+json.dumps(kb["compatibility_graph"], separators=(",",":")))
    return head+DB+"\n".join(rows)+"\n"+rest


def retail_query(prompt, system):
    if system:
        payload = system.rsplit("World constraints: ",1)[1]
    else:
        payload = prompt.split("The user has constraints ",1)[1]
    spec = json.JSONDecoder().raw_decode(payload)[0]
    rt.check(spec["domain"]=="retail","Unexpected shopping profile")
    features = [CAPTIONS[x] for x in spec["constraints"]["required_features"]]
    brand, store = spec["preferences"]
    return ("Write a concise English shopping request in your own words. Only express the following needs: "
            +", ".join(features)+". Use these exact feature phrases and do not invent more features. "
            "Unrelated tasks may require separate purchases. Ask for compatible choices within a modest budget. "
            f"Mention {brand} as the preferred brand and {store} as the preferred shop, both optional. "
            "No digits, quantities, prices, dates or number words. Output the request only."), system


def augment(prompt, system):
    if not system or system.startswith("Original request:"):
        if '"domain": "retail"' in (system or prompt):
            return retail_query(prompt,system)
        return s3.augment(prompt,system)
    draft = "FORMAT CONTRACT:" in system
    if "retail product recommendation assistant" in (system if draft else prompt):
        if draft:
            return prompt, system+(
                " Keep the basket minimal. Buy only categories needed for required features. "
                "A cartridge does not require buying a printer, nor a headset a console. "
                "No duplicate categories. Each product must contribute a required feature.")
        return retail_table(prompt), system+(
            " The catalogue is a table. Compare the selected keys with the features column, not their names. "
            "For each category, check the required features it can supply. [] means no features. "
            "An incompatible pair matters only if BOTH keys are in the basket. "
            "Change exactly one key in its existing category. Choose a replacement that fills any missing "
            "features, respects the budget and works with retained keys. Do not add products. Keep order. "
            "Use name and numeric price from the selected row, and recompute the sum.")
    rt.check("travel planning assistant" in (system if draft else prompt),"Unexpected travel task")
    if draft:
        return prompt, system+s3.TIMING+(
            " Keep the trip concise and affordable. Count distinct destinations, not venues. "
            "The day numbers must be integers. Use valid JSON without null values.")
    return prompt, system+s3.TIMING+(
        " Check the actual city of every key. Count distinct visited cities outside home. "
        "Ground transfers between venues in different cities are permitted using the travel matrix. "
        "Allow the full transfer gap even BEFORE a flight. If timing is tight, schedule activities "
        "early and leave the departure day free of optional visits. A flight to a new city can be the "
        "first event of a new day. Preserve overnight locations and the last flight home. "
        "Prefer small time changes over substitutions where sufficient. Correct the actual violation. "
        "No invented database keys. Retain a real visit in every destination.")


def inputs(row):
    return [list(augment(c["prompt"], c["system"])) for c in row.get("calls", [])]


def replay(row,d,seed):
    original = rt.original.replay(row,d,seed,rt.Client())
    rt.check(row["inference_inputs"] == inputs(original), "Changed inputs")
    return original


def check_budget(one,two,three):
    rt.check(s3.need_more(one,two), "Unexpected earlier boundary")
    rt.check(sum(three["counts"]["travel"].values())==s3.LIMIT, "S3 incomplete")
    for d in LIMITS:
        prior = s1.SPENT[d]+s1.LIMITS[d]+s2.LOCAL_CAP+(s3.LIMIT if d=="travel" else s2.LIMIT)
        rt.check(prior+LIMITS[d] <= rt.CAP[d], "Candidate ceiling")
    # Even with all local worlds and every prior raw acceptance counted, is a gap guaranteed?
    return {d:LIMITS[d] if s2.LOCAL_CAP+sum(x["counts"].get(d,{}).get("accepted",0)
            for x in (one,two,three)) < GAPS[d] else 0 for d in LIMITS}


def identity(base, parent_sha, limits):
    info = s3.identity(base,parent_sha)
    file = Path(__file__)
    info["code"].append(dict(name=file.name,sha256=hashlib.sha256(file.read_bytes().replace(b"\r\n",b"\n")).hexdigest()))
    info.pop("limit")
    info.update(protocol="dual_s4", start=START, limits=limits)
    return info


def schedule(counts,limits):
    left = {d:limits[d]-sum(c.values()) for d,c in counts.items()}
    rt.check(min(left.values())>=0, "Exceeded planned prefix")
    jobs = []
    while len(jobs)<rt.BATCH and any(left.values()):
        for d in ("retail","travel"):
            if left[d] and len(jobs)<rt.BATCH:
                jobs.append((d,START+limits[d]-left[d]))
                left[d] -= 1
    return jobs


def run():
    from transformers import AutoTokenizer
    s3.check_stop()
    rt.check_stop(ROOT)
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
    rt.check(s3.identity(base,hashes[:2])==rt.read(s3.ROOT/"experiment.identity.json"),"Changed S3 identity")
    for i in range(s3.LIMIT):
        key = f"raw/travel/{i:07d}.json"
        rt.check(s3.sha(s3.ROOT/key)==parents[2]["files"][key], "Changed S3 evidence")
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
        s3.check_stop()
        rt.check_stop(ROOT)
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
