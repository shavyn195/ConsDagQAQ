"""Bounded, retail-only follow-up with category-aware language. No answer key or verifier hint."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time

import rtmed_supplement as s1
from rtmed_supplement import rt

ROOT = rt.ROOT.with_name("rtmed5090_s2")
START, LIMIT, LOCAL_CAP = 32300000, 960, 96
GAP = 517  # joint-04 after strict checks
GUIDE = ("Duplex means double-sided printing and colour means colour printing. "
         "High-yield and recyclable describe cartridges. Portable, offline-play and streaming describe "
         "game consoles. Noise-cancelling and microphone apply to headsets. Wireless can describe "
         "a printer or a headset. Use only features from the request.")


def augment(prompt, system):
    if not system or system.startswith("Original request:"):
        sentence = ("Write a natural English shopping request, in the first person, for compatible purchases "
                    "within a reasonable budget. Mention every required feature using its exact name and "
                    "the correct use. Separate unrelated functions across purchases. Use the first preference "
                    "as a brand and the last as a store, both optional. Avoid travel, dates, durations, "
                    "explicit prices, quantities, digits, ordinals and number words. Output the request only. ")
        if not system:
            part = prompt.split("The user has constraints ", 1)[1]
            spec = json.JSONDecoder().raw_decode(part)[0]
            rt.check(spec["domain"] == "retail", "Not retail")
            return sentence+GUIDE+"\n"+json.dumps(spec, ensure_ascii=False), None
        return sentence+GUIDE, system
    if "FORMAT CONTRACT:" in system:
        return prompt, system+" "+GUIDE+(
            " Include only categories needed by the required features. Choose one option per needed category. "
            "Do not buy a matching accessory unless it adds a required feature. "
            "Respect budget and pairwise compatibility. Use real product keys and prices.")
    return prompt, system+" "+GUIDE+(
        " The incompatible_pairs list forbids a combination only if BOTH keys are selected. "
        "Identify the violation in the draft. Compare alternative catalogue entries in the responsible "
        "category against all retained entries for compatibility, cost and required features. "
        "Change only one key, with its corresponding name and price, and recompute the total. "
        "Keep the other entries in order. No new categories or extra accessories.")


def inputs(row):
    return [list(augment(c["prompt"], c["system"])) for c in row.get("calls", [])]


def replay(row, seed):
    original = rt.original.replay(row, "retail", seed, rt.Client())
    rt.check(row["inference_inputs"] == inputs(original), "Changed input")
    return original


def decide(parent):
    for domain, n in s1.LIMITS.items():
        rt.check(sum(parent["counts"][domain].values()) == n, "Incomplete S1")
        rt.check(s1.SPENT[domain]+n+LOCAL_CAP+(LIMIT if domain=="retail" else 0) <= rt.CAP[domain],
                 "Candidate ceiling")
    # Even if every local world and every first-pass acceptance survives, is there a gap?
    return parent["counts"]["retail"].get("accepted", 0)+LOCAL_CAP < GAP


def run():
    from transformers import AutoTokenizer
    for d in (rt.ROOT, s1.ROOT, ROOT):
        rt.check_stop(d)
    rt.check(not (ROOT/"complete.json").exists(), "S2 already finished")
    rt.check((s1.ROOT/"run.rc").read_text().strip()=="0", "Parent failed")
    s1raw = (s1.ROOT/"complete.json").read_bytes()
    parent = json.loads(s1raw)
    ident = rt.identity()
    rt.check(ident == rt.read(rt.ROOT/"experiment.identity.json"), "Environment changed")
    rt.check(rt.read(s1.ROOT/"experiment.identity.json") == dict(
        protocol="supplement_s1", parent=s1.PARENT, start=s1.START, limits=s1.LIMITS, spent=s1.SPENT,
        base=ident, code=s1.fingerprint_files([Path(s1.__file__)])), "S1 changed")
    rt.check(hashlib.sha256((rt.ROOT/"selection.json").read_bytes()).hexdigest()==s1.PARENT, "Bad source")
    if not decide(parent):
        rt.write(ROOT/"skipped.json", dict(reason="check_strict_gap_first"))
        return
    files = parent["files"]
    rt.check(len(files) == sum(s1.LIMITS.values()), "Invalid S1 size")
    for d, n in s1.LIMITS.items():
        for i in range(n):
            key = f"raw/{d}/{i:07d}.json"
            rt.check(hashlib.sha256((s1.ROOT/key).read_bytes()).hexdigest()==files[key], "S1 changed")
    s1.bind_run(ROOT, dict(protocol="retail_s2", start=START, limit=LIMIT, local_cap=LOCAL_CAP, base=ident,
                           parent=hashlib.sha256(s1raw).hexdigest(),
                           code=s1.fingerprint_files([Path(s1.__file__), Path(__file__)])))
    os.environ["TONGYI_JUDGE_CACHE"] = str(ROOT/"dialogues.sqlite3")
    tok = AutoTokenizer.from_pretrained(rt.MODEL, local_files_only=True)
    folder = ROOT/"raw"/"retail"
    folder.mkdir(parents=True, exist_ok=True)
    usage, counts, files = Counter(), Counter(), {}
    def account(path):
        i = len(files)
        rt.check(i < LIMIT and path.name == f"{i:07d}.json", "Noncontiguous")
        buf = path.read_bytes()
        row = replay(json.loads(buf), START+i)
        counts[s1.status(row, tok)] += 1
        files[path.relative_to(ROOT).as_posix()] = hashlib.sha256(buf).hexdigest()
    for path in sorted(folder.glob("*.json")):
        account(path)
    engine, start = None, time.monotonic()
    while True:
        for d in (rt.ROOT, s1.ROOT, ROOT):
            rt.check_stop(d)
        state = dict(counts=dict(retail=counts), seconds=round(time.monotonic()-start, 2), usage=usage)
        rt.write(ROOT/"progress.json", state)
        print(json.dumps(state), flush=True)
        if len(files) == LIMIT:
            rt.write(ROOT/"complete.json", dict(state, files=files))
            return
        rt.check(len(files)<192 or counts["accepted"], "Zero retail yield")
        if engine is None:
            engine = rt.build_generator(tok, usage)
        def generate(reqs):
            batch = []
            for p, n, s in reqs:
                q, sys = augment(p, s)
                batch.append((q, n, sys))
            return engine(batch)
        tasks = [("retail", START+i) for i in range(len(files), min(LIMIT, len(files)+rt.BATCH))]
        for (_, seed), row in zip(tasks, rt.batch(tasks, generate), strict=True):
            path = folder/f"{seed-START:07d}.json"
            rt.check(not path.exists(), "Would overwrite")
            row["inference_inputs"] = inputs(row)
            rt.write(path, row)
            account(path)


if __name__ == "__main__":
    from filelock import FileLock
    ROOT.mkdir(exist_ok=True, parents=True)
    with FileLock(str(ROOT/"generator.lock"), timeout=0):
        run()
