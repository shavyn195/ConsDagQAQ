"""Travel S3. Model-only calendar/transfer clarification, with no solved itineraries or verifier hints."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import time

import rtmed_retail_s2 as s2
from rtmed_retail_s2 import s1, rt

ROOT = rt.ROOT.with_name("rtmed5090_s3")
START, LIMIT, GAP = 32400000, 1536, 500
PARENTS = (rt.ROOT, s1.ROOT, s2.ROOT)
TIMING = (
    " Write each day chronologically. Each hotel is an overnight stay, not a daytime event. "
    "List it LAST on its day, in the city where that day ends, with NO start_time or end_time. "
    "Exactly one hotel per night, no hotel on the last day. Record HH:MM start_time and end_time "
    "for each activity, meal and flight. Respect catalogue durations and use the actual departure "
    "and arrival cities. Count only non-home cities with real visits, never just an airport transfer. "
    "Depart home on day 1 and return on the final day.")
EDIT = (
    " Check gaps between all consecutive timed events including across overnight stays. "
    "For a flight the required transfer gap BEFORE takeoff is measured to the DESTINATION. "
    "The flight itself does not count as this gap. If a meal ends at 12:00 and the next destination "
    "is 180 minutes away, the flight must depart at 15:00 or later. Use the actual matrix in this task. "
    "When a gap is too short, move the visit earlier or the flight later within the same day, "
    "preserving durations and leaving ample margin before midnight. Preserve already valid items and keys.")
STYLES = ("as an informal message to a travel agent", "as a question followed by a preference",
          "starting with what makes a trip worthwhile for you", "in a concise conversational tone",
          "starting with a personal interest", "as a direct planning request")


def augment(prompt, system):
    if not system or system.startswith("Original request:"):
        # Wording depends only on the visible user profile, never the sampled plan or its verdict.
        style = STYLES[int(hashlib.sha256((system or prompt).encode()).hexdigest()[:8], 16) % len(STYLES)]
        return (prompt+" Ask for an itinerary "+style+". Include your travel interests. "
                "Avoid dates, seasons, holidays and calendar references. Do not name a destination."), system
    if "FORMAT CONTRACT:" in system:
        rt.check("travel planning assistant" in system, "Unexpected domain")
        return prompt, system+TIMING
    return prompt, system+TIMING+EDIT


def inputs(row):
    return [list(augment(c["prompt"], c["system"])) for c in row.get("calls", [])]


def replay(row, seed):
    original = rt.original.replay(row, "travel", seed, rt.Client())
    rt.check(row["inference_inputs"] == inputs(original), "Changed travel inputs")
    return original


def need_more(first, second):
    rt.check(s2.decide(first), "Unexpected S2 parent")
    rt.check(sum(second["counts"]["retail"].values()) == s2.LIMIT, "Incomplete S2")
    rt.check(s1.SPENT["travel"]+s1.LIMITS["travel"]+s2.LOCAL_CAP+LIMIT <= rt.CAP["travel"],
             "Travel ceiling exceeded")
    return first["counts"]["travel"].get("accepted", 0)+s2.LOCAL_CAP < GAP


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity(base, parent_sha):
    code = []
    for src in (s1.__file__, s2.__file__, __file__):
        p = Path(src)
        code.append(dict(name=p.name, sha256=hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()))
    return dict(protocol="travel_s3", start=START, limit=LIMIT, base=base, parents=parent_sha, code=code)


def check_stop():
    for root in (*PARENTS, ROOT):
        rt.check_stop(root)


def run():
    from transformers import AutoTokenizer
    check_stop()
    rt.check(not any((ROOT/key).exists() for key in ("complete.json", "skipped.json")), "S3 already finished")
    rt.check(sha(rt.ROOT/"selection.json")==s1.PARENT, "Wrong source")
    for root in PARENTS[1:]:
        rt.check((root/"run.rc").read_text().strip()=="0", "Parent failed")
    first, second = [rt.read(root/"complete.json") for root in PARENTS[1:]]
    if not need_more(first, second):
        rt.write(ROOT/"skipped.json", dict(reason="review_travel_gap"))
        return
    parent_sha = [sha(root/"complete.json") for root in PARENTS[1:]]
    base = rt.identity()
    rt.check(base==rt.read(rt.ROOT/"experiment.identity.json"), "Environment changed")
    rt.check(rt.read(s2.ROOT/"experiment.identity.json")==dict(protocol="retail_s2", start=s2.START,
             limit=s2.LIMIT, local_cap=s2.LOCAL_CAP, base=base, parent=parent_sha[0],
             code=s1.fingerprint_files([Path(s1.__file__),Path(s2.__file__)])), "Wrong S2 identity")
    for i in range(s2.LIMIT):
        key = f"raw/retail/{i:07d}.json"
        rt.check(sha(s2.ROOT/key)==second["files"][key], "S2 evidence changed")
    s1.bind_run(ROOT, identity(base, parent_sha))
    os.environ["TONGYI_JUDGE_CACHE"] = str(ROOT/"dialogues.sqlite3")
    tok = AutoTokenizer.from_pretrained(rt.MODEL, local_files_only=True)
    folder = ROOT/"raw"/"travel"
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
        check_stop()
        state = dict(counts=dict(travel=counts), seconds=round(time.monotonic()-start, 2), usage=usage)
        rt.write(ROOT/"progress.json", state)
        print(json.dumps(state), flush=True)
        if len(files) == LIMIT:
            rt.write(ROOT/"complete.json", dict(state, files=files))
            return
        rt.check(len(files)<192 or counts["accepted"], "Zero travel yield")
        if engine is None:
            engine = rt.build_generator(tok, usage)

        def generate(reqs):
            batch = []
            for p, n, s in reqs:
                q, sys = augment(p, s)
                batch.append((q, n, sys))
            return engine(batch)

        tasks = [("travel", START+i) for i in range(len(files), min(LIMIT, len(files)+rt.BATCH))]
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
