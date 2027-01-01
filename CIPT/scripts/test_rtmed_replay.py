"""CPU preflight against prior generated dialogues, with no network and an ephemeral cache."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path("cmd-dpo/scripts").resolve()))
import rtmed5090 as rt


def replay_sample(rows, tok):
    lookup, sizes = {}, []
    for row in rows:
        for call in row.get("calls", []):
            key = (call["prompt"], call["system"])
            rt.check(lookup.setdefault(key, call["response"]) == call["response"], "Conflicting fixture")
    def generate(reqs):
        sizes.append(len(reqs))
        for req in reqs:
            rt.encode(tok, req)
        return [lookup[(prompt, system)] for prompt, _, system in reqs]
    keys = [(r["domain"], r["seed"]) for r in rows]
    answers = rt.batch(keys, generate)
    counts, digest = Counter(), hashlib.sha256()
    for got, expected in zip(answers, rows, strict=True):
        for name in ("calls", "pair", "sft", "status", "domain", "seed"):
            rt.check(json.loads(json.dumps(got.get(name))) == expected.get(name), name)
        rt.original.replay(json.loads(json.dumps(got)), *[got[k] for k in ("domain", "seed")], rt.Client())
        counts[rt.original.eligible(got, tok)] += 1
        digest.update(json.dumps(got, sort_keys=True, ensure_ascii=False).encode())
    rt.check(rt.batch(keys, lambda requests: []) == answers, "Resume changed dialog")
    return sizes, dict(counts), digest.hexdigest()


def sample(root, count=48):
    rows = []
    for i in range(count):
        for d in rt.QUOTAS:
            rows.append(rt.read(root/"raw"/d/f"{i:07d}.json"))
    return rows


if __name__ == "__main__":
    from transformers import AutoTokenizer
    path = rt.MODEL if (rt.MODEL/"tokenizer.json").exists() else rt.original.TOK
    tok = AutoTokenizer.from_pretrained(path, local_files_only=True)
    rows = rt.read(Path(sys.argv[1])) if len(sys.argv) == 2 else sample(Path("data/processed/cmdpo/local4060_v2"))
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TONGYI_JUDGE_CACHE"] = str(Path(tmp)/"replay.sqlite3")
        print(json.dumps(replay_sample(rows, tok)))
