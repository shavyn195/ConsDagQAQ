"""Disjoint second RT-MED stream. Run at CIPT root, isolated from frozen training."""
import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import sys
import time

HERE = Path(__file__).resolve().parent
if (HERE/"src").is_dir():
    sys.path.insert(0, str(HERE/"src/cmd-dpo/scripts"))
import local4060_rtmed as original
from common.provenance import bind_run, fingerprint_files
from common.tongyi_judge import cached_complete
from cmdpo.rtmed import propose

ROOT = Path("data/processed/cmdpo/rtmed5090_v1")
MODEL = Path("models/Qwen3-4B-Instruct-2507")
NAME = "Qwen/Qwen3-4B-Instruct-2507:bf16-vllm"
START = 32020000
CAP = {"travel": 20000, "retail": 16000}
QUOTAS = original.QUOTAS
LOCAL_ID = "5431127455529749675364a1b053c5228771cf2b539b72974b1f055a01416094"
BATCH = 96
ENGINE = dict(max_model_len=8192, seed=5090, max_num_seqs=BATCH, gpu_memory_utilization=0.84,
              enforce_eager=True, dtype="bfloat16", generation_config="vllm")
SAMPLE = dict(temperature=0.0, repetition_penalty=1.0, seed=5090, stop_token_ids=[151645, 151643])
read = lambda path: json.loads(path.read_text(encoding="utf8"))
write = original.write


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def local_prefix(root):
    digest = hashlib.sha256((root/"experiment.identity.json").read_bytes()).hexdigest()
    check(digest == LOCAL_ID, "Unexpected 4060 source")
    return validate_prefix(dict(sha256=digest, **{d: read(root/f"{d}.progress.json") for d in QUOTAS}))


def validate_prefix(prefix):
    check(prefix["sha256"] == LOCAL_ID, "Unbound local prefix")
    for d, n in QUOTAS.items():
        s = prefix[d]
        check(s["target"] == n and 0 <= s["retained"] <= n
              and s["retained"] == s["reasons"].get("accepted", 0)
              and sum(s["reasons"].values()) == s["world_trials"] <= CAP[d], d)
    return prefix


def remaining(local, counts, d):
    return max(0, QUOTAS[d] - local[d]["retained"] - counts[d]["accepted"])


def schedule(local, counts):
    """Prefer the slower retail stream. Respect combined per-domain candidate ceilings."""
    room = {d: CAP[d]-local[d]["world_trials"]-sum(counts[d].values()) for d in QUOTAS}
    todo = []
    for i in range(BATCH):
        pool = [d for d in QUOTAS if remaining(local, counts, d) and room[d] > 0]
        if not pool:
            break
        d = max(pool, key=lambda k: (remaining(local, counts, k) * (2 if k == "retail" else 1))
                / (1+sum(dom == k for dom, _ in todo)))
        todo.append((d, START+sum(counts[d].values())+sum(dom == d for dom, _ in todo)))
        room[d] -= 1
    return todo


class Need(Exception):
    pass


class Client:
    model = NAME
    base_url = "offline-vllm://rtmed5090_v1"

    def __init__(self, answer=None):
        self.answer = answer

    def complete(self, prompt, *, max_tokens, system=None):
        if self.answer is None:
            raise Need(prompt, max_tokens, system)
        return self.answer


def batch(pending, generate):
    """Run the original dialogue until its next cache miss. Batch only independent misses."""
    completed = {}
    for stage in range(5):  # query, optional retry, draft, edit, final replay
        requests = {}
        for key in pending:
            if key in completed:
                continue
            try:
                completed[key] = propose(*key, Client(), literal_json=True)
            except Need as miss:
                requests.setdefault(miss.args, None)
        if not requests:
            return [completed[key] for key in pending]
        check(stage < 4, "Unexpected fifth request")
        answers = generate(list(requests))
        for (prompt, limit, system), answer in zip(requests, answers, strict=True):
            check(isinstance(answer, str), "Incomplete generation")
            result = cached_complete(Client(answer), prompt, max_tokens=limit, system=system)
            check(result == answer, "Cache collision")
    raise RuntimeError("Unfinished dialogue")


def encode(tok, req):
    prompt, limit, system = req
    messages = [{"role": "user", "content": prompt}]
    if system:
        messages.insert(0, {"role": "system", "content": system})
    text = tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, enable_thinking=False)
    ids = tok.encode(text, add_special_tokens=False)
    check(len(ids)+limit <= ENGINE["max_model_len"], "Prompt would be truncated")
    return {"prompt_token_ids": ids}


def build_generator(tok, usage):
    from vllm import LLM, SamplingParams
    engine = LLM(model=str(MODEL), **ENGINE)

    def generate(requests):
        inputs = [encode(tok, r) for r in requests]
        params = [SamplingParams(max_tokens=r[1], **SAMPLE) for r in requests]
        results = engine.generate(inputs, params, use_tqdm=False)
        texts = []
        for request, res in zip(inputs, results, strict=True):
            check(res.finished and len(res.outputs) == 1 and
                  list(res.prompt_token_ids) == request["prompt_token_ids"], "Reordered generation")
            out = res.outputs[0]
            check(out.finish_reason in ("stop", "length"), "Incomplete vLLM output")
            usage.update(calls=1, prompt_tokens=len(res.prompt_token_ids), completion_tokens=len(out.token_ids),
                         length_stops=int(out.finish_reason == "length"))
            texts.append(out.text)
        return texts
    return generate


def source_files():
    src = Path(original.__file__).resolve().parent
    return [Path(__file__), src/"local4060_rtmed.py", src/"prepare_rtmed.py", src/"audit_data.py",
            src.parents[1]/"common/tongyi_judge.py", *sorted((src.parent/"cmdpo").glob("*.py"))]


def identity():
    shards = set(read(MODEL/"model.safetensors.index.json")["weight_map"].values())
    files = sorted(MODEL/f for f in shards) + sorted(MODEL.glob("*.json"))
    check(shards and all(f.is_file() for f in files), "Missing weights")
    return dict(protocol="rtmed5090_v1", model=NAME, seed=START, engine=ENGINE, sampling=SAMPLE,
                caps=CAP, targets=QUOTAS, local_identity=LOCAL_ID,
                versions={k: importlib.metadata.version(k) for k in ("transformers", "vllm", "torch")},
                code=fingerprint_files(source_files()), weights=fingerprint_files(files))


def recover(root, tok):
    counts = {d: Counter() for d in QUOTAS}
    for d in QUOTAS:
        folder = root/"raw"/d
        folder.mkdir(parents=True, exist_ok=True)
        for i, path in enumerate(sorted(folder.glob("*.json"))):
            check(path.name == f"{i:07d}.json", "Gap in raw files")
            row = original.replay(read(path), d, START+i, Client())
            counts[d][original.eligible(row, tok)] += 1
    return counts


def check_stop(root):
    if any(p.exists() for p in (root/"PAUSE", Path("logs/rtx5090_v1/launch/STOP_AFTER_PHASE"),
                                Path("logs/rtx5090_v1/launch/dual.cancel"))):
        raise SystemExit(94)
    check(shutil.disk_usage(root).free > 4*1024**3, "Low disk space")


def run(root, tok):
    check_stop(root)
    check(not (root/"selection.json").exists(), "Generation already frozen")
    check(read(Path("runs/cc_rules_5090_v1/decision.json"))["release_gpu"] is True, "CC not closed")
    local = validate_prefix(read(root/"local_prefix.json"))
    bind_run(root, identity())
    os.environ["TONGYI_JUDGE_CACHE"] = str(root/"dialogues.sqlite3")
    counts = recover(root, tok)
    usage, start, generate = Counter(), time.monotonic(), None
    while True:
        check_stop(root)
        latest = validate_prefix(read(root/"local_prefix.json"))
        for d in QUOTAS:
            check(all(latest[d][k] >= local[d][k] for k in ("retained", "world_trials")), "Regressed prefix")
        local = latest
        state = dict(local=local, remote={d: dict(world_trials=sum(c.values()), reasons=dict(c),
                     retained=c["accepted"], remaining=remaining(local, counts, d)) for d, c in counts.items()},
                     session_seconds=round(time.monotonic()-start, 2), session_tokens=dict(usage))
        write(root/"progress.json", state)
        print(json.dumps([state["session_seconds"], state["remote"], dict(usage)]), flush=True)
        if not any(remaining(local, counts, d) for d in QUOTAS):
            state["take_remote"] = {d: n-local[d]["retained"] for d, n in QUOTAS.items()}
            state["identity_sha256"] = hashlib.sha256((root/"experiment.identity.json").read_bytes()).hexdigest()
            state["raw_sha256"] = {str(p.relative_to(root).as_posix()): hashlib.sha256(p.read_bytes()).hexdigest()
                                   for p in sorted((root/"raw").glob("*/*.json"))}
            write(root/"selection.json", state)
            return
        for d, c in counts.items():
            check(sum(c.values()) < 128 or c["accepted"] > 0, f"Zero yield: {d}")
            check(not remaining(local, counts, d) or sum(c.values())+local[d]["world_trials"] < CAP[d],
                  f"Candidate budget exhausted: {d}")
        if generate is None:
            generate = build_generator(tok, usage)
        tasks = schedule(local, counts)
        check(tasks, "No remaining budget")
        for (d, seed), row in zip(tasks, batch(tasks, generate), strict=True):
            verified = original.replay(json.loads(json.dumps(row)), d, seed, Client())
            status = original.eligible(verified, tok)
            p = root/"raw"/d/f"{seed-START:07d}.json"
            check(not p.exists(), "Refusing overwrite")
            write(p, row)
            counts[d][status] += 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["generate", "check"])
    args = ap.parse_args()
    from filelock import FileLock
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(MODEL, local_files_only=True)
    if args.action == "check":
        info = identity()
        validate_prefix(read(ROOT/"local_prefix.json"))
        print(json.dumps(info))
    else:
        with FileLock(str(ROOT/"generator.lock"), timeout=0):
            run(ROOT, tok)
