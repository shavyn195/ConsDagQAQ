"""Disjoint Qwen supplement. No solver outputs, gold plans or verifier feedback in prompts."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time

import rtmed5090 as rt
from common.provenance import bind_run, fingerprint_files

ROOT = rt.ROOT.with_name("rtmed5090_s1")
START = 32100000
# Includes the local tail past selection (2992 and 4069), even though it cannot enter training.
SPENT = {"travel": 2992+6395, "retail": 4069+6565}
LIMITS = {"retail": 960, "travel": 4800}
PARENT = "5fe2012758c66592cad0e7f1af801347e25f3fdc9f90f3f5b1d45319f4e2fbe0"


def augment(prompt, system):
    if not system or system.startswith("Original request:"):
        if '"domain": "retail"' in (system or prompt):
            extra = (" State each required feature by its exact name. Make it a natural shopping request."
                     " The first preference is a brand, the other is the store. Make both optional."
                     " Colour means colour printing, duplex means double-sided printing.")
        else:
            extra = (" Describe your interests in your own words. Omit calendar dates, seasons, holidays,"
                     " weekdays and start or end periods. Ask for a concrete itinerary.")
        return prompt + extra, system
    draft = "FORMAT CONTRACT:" in system
    retail = "retail product recommendation assistant" in (system if draft else prompt)
    if retail:
        extra = (" Select the smallest bundle of distinct categories that covers all required features."
                 " Each product must add a required feature. Omit unrelated accessories. Check prices"
                 " and incompatible_pairs. Use literal names, keys and prices from the product catalogue.")
        if not draft:
            extra += (" Repair by replacing just one product in its current position with a different"
                      " product in the same category. Preserve all other keys. Check the replacement's"
                      " features, price and compatibility against every retained product. Recompute the total.")
    else:
        extra = (" Fly from home on the first day, include a real activity or meal in each destination,"
                 " stay overnight in the current city and fly back home on the last day before the deadline."
                 " Use the listed flight durations, include start_time and end_time in HH:MM for flights,"
                 " restaurants and activities. Leave transit time between consecutive events. No hotel after"
                 " the return flight. Use catalogue prices and sum all items.")
    return prompt, system + extra


def with_inputs(row):
    # The base dialogue stays byte-replayable. Save the actual inputs sent to vLLM alongside it.
    row["inference_inputs"] = [list(augment(c["prompt"], c["system"])) for c in row.get("calls", [])]
    return row


def replay(row, domain, seed):
    base = rt.original.replay(row, domain, seed, rt.Client())
    rt.check(with_inputs(base)["inference_inputs"] == row["inference_inputs"], "Wrong inference inputs")
    return base


def status(row, tok):
    if row["status"] != "accepted":
        return row["status"]
    pair = row["pair"]
    ids = rt.original.data.prompt_ids(tok, pair["system_prompt"], pair["query"])
    if hasattr(ids, "keys"):
        ids = ids["input_ids"]
    rt.check(ids and isinstance(ids[0], int), "Invalid prompt IDs")
    texts = [pair[k]["text"] for k in ("chosen", "rejected")] + [row["sft"]["target_with_trace"]]
    return "accepted" if len(ids)+1+max(len(tok.encode(t, add_special_tokens=False)) for t in texts) <= 4096 else "overlength"


def schedule(counts):
    jobs = []
    for d, size in (("retail", 48), ("travel", 96)):
        n = sum(counts[d].values())
        rt.check(n <= LIMITS[d] <= rt.CAP[d]-SPENT[d], "Budget")
        jobs.extend((d, START+i) for i in range(n, min(LIMITS[d], n+min(size, rt.BATCH-len(jobs)))))
    return jobs


def run():
    from transformers import AutoTokenizer
    rt.check_stop(ROOT)
    rt.check_stop(rt.ROOT)
    rt.check(not (ROOT/"complete.json").exists(), "Already completed")
    rt.check(hashlib.sha256((rt.ROOT/"selection.json").read_bytes()).hexdigest() == PARENT, "Parent changed")
    identity = rt.identity()
    rt.check(identity == rt.read(rt.ROOT/"experiment.identity.json"), "Changed environment")
    bind_run(ROOT, dict(protocol="supplement_s1", parent=PARENT, start=START, limits=LIMITS, spent=SPENT,
                        base=identity, code=fingerprint_files([Path(__file__)])))
    os.environ["TONGYI_JUDGE_CACHE"] = str(ROOT/"dialogues.sqlite3")
    tok = AutoTokenizer.from_pretrained(rt.MODEL, local_files_only=True)
    counts = {d: Counter() for d in LIMITS}
    hashes = {}
    def record(path, d, i):
        rt.check(path.name == f"{i:07d}.json", "Missing world")
        raw = path.read_bytes()
        counts[d][status(replay(json.loads(raw), d, START+i), tok)] += 1
        hashes[path.relative_to(ROOT).as_posix()] = hashlib.sha256(raw).hexdigest()
    for d in LIMITS:
        folder = ROOT/"raw"/d
        folder.mkdir(parents=True, exist_ok=True)
        for i, path in enumerate(sorted(folder.glob("*.json"))):
            record(path, d, i)
    usage, engine, start = Counter(), None, time.monotonic()
    while True:
        rt.check_stop(ROOT)
        rt.check_stop(rt.ROOT)
        state = dict(counts=counts, seconds=round(time.monotonic()-start, 2), usage=usage)
        rt.write(ROOT/"progress.json", state)
        print(json.dumps(state), flush=True)
        jobs = schedule(counts)
        if not jobs:
            rt.write(ROOT/"complete.json", dict(state, files=hashes))
            return
        for d, c in counts.items():
            rt.check(sum(c.values()) < 192 or c["accepted"], "Zero yield: "+d)
        if engine is None:
            engine = rt.build_generator(tok, usage)
        def generate(reqs):
            transformed = []
            for p, n, s in reqs:
                prompt, system = augment(p, s)
                transformed.append((prompt, n, system))
            return engine(transformed)
        for (d, seed), row in zip(jobs, rt.batch(jobs, generate), strict=True):
            i = seed-START
            path = ROOT/"raw"/d/f"{i:07d}.json"
            rt.check(not path.exists(), "Refusing overwrite")
            rt.write(path, with_inputs(row))
            record(path, d, i)


if __name__ == "__main__":
    from filelock import FileLock
    ROOT.mkdir(exist_ok=True, parents=True)
    with FileLock(str(ROOT/"generator.lock"), timeout=0):
        run()
