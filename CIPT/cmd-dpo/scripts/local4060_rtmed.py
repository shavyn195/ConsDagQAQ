"""Local 4060 RT-MED stream. One sequential worker per domain, no remote API."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import urllib.request

import _bootstrap
from cmdpo import data
from cmdpo.rtmed import propose
from common.provenance import bind_run, fingerprint_files
from prepare_rtmed import export

URL = "http://127.0.0.1:18460"
MODEL = "cipt-qwen3-4b-2507:local"
TOK = Path("models/Qwen3-4B-Instruct-2507-tokenizer")
WEIGHTS = "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"
OPTIONS = dict(num_ctx=8192, temperature=0, seed=5090, repeat_penalty=1.0)
QUOTAS = {"travel": 896, "retail": 704}


def wait_for_headroom():
    """Pace new requests only. Never change system power or fan settings."""
    def temperature():
        value = subprocess.check_output(["nvidia-smi", "-i", "0", "--query-gpu=temperature.gpu",
                                         "--format=csv,noheader,nounits"], text=True, timeout=10)
        return int(value.strip())
    if temperature() >= 83:
        for _ in range(60):
            time.sleep(3)
            if temperature() <= 76:
                return
        raise RuntimeError("GPU did not cool down in three minutes")


def rpc(path, body=None):
    # Never forward local requests to the system proxy.
    payload = None if body is None else json.dumps(body).encode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(URL + "/api/" + path, payload, {"Content-Type": "application/json"})
    with opener.open(req, timeout=240) as res:
        result = json.load(res)
    if "error" in result:
        raise RuntimeError(result["error"])
    return result


def write(path, row):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf8")
    tmp.replace(path)


class Local:
    model = MODEL
    base_url = URL

    def __init__(self, tok):
        self.tok = tok
        self.usage = Counter()

    def complete(self, prompt, *, max_tokens, system=None):
        messages = [{"role": "user", "content": prompt}]
        if system:
            messages.insert(0, {"role": "system", "content": system})
        text = self.tok.apply_chat_template(messages, tokenize=False, add_generation_prompt=True,
                                            enable_thinking=False)
        size = len(self.tok.encode(text, add_special_tokens=False))
        if size + max_tokens > OPTIONS["num_ctx"]:
            raise ValueError(f"Context would overflow: {size}+{max_tokens}")
        wait_for_headroom()
        result = rpc("generate", dict(model=self.model, prompt=text, raw=True, stream=False,
                                      options=dict(OPTIONS, num_predict=max_tokens), keep_alive="10m"))
        if not result.get("done") or result.get("model") != self.model:
            raise RuntimeError("Incomplete response or wrong model")
        self.usage.update(requests=1, responses=1, prompt_tokens=result.get("prompt_eval_count", 0),
                          completion_tokens=result.get("eval_count", 0),
                          length_stops=int(result.get("done_reason") == "length"))
        return result["response"]


def eligible(row, tok):
    if row["status"] != "accepted":
        return row["status"]
    p = row["pair"]
    prefix = data.prompt_ids(tok, p["system_prompt"], p["query"])
    answers = [p[k]["text"] for k in ("chosen", "rejected")] + [row["sft"]["target_with_trace"]]
    lengths = [len(tok.encode(t, add_special_tokens=False)) for t in answers]
    return "accepted" if len(prefix) + max(lengths) + 1 <= 4096 else "overlength"


def replay(row, domain, seed, client):
    if (row["domain"], row["seed"]) != (domain, seed):
        raise ValueError("Mismatched world")
    fresh = propose(domain, seed, client, replay=row.get("calls", []), offline=True, literal_json=True)
    for k in ("status", "model", "editor_model", "calls", "pair", "sft"):
        if json.loads(json.dumps(fresh.get(k))) != row.get(k):
            raise ValueError(f"Offline mismatch for {domain}/{seed}/{k}")
    return fresh


def stream(root, domain, seed, limit, tok, stop):
    folder = root / "raw" / domain
    folder.mkdir(parents=True, exist_ok=True)
    client = Local(tok)
    kept, reasons, usage = [], Counter(), Counter()
    drafts = 0
    elapsed = 0.
    start = time.monotonic()
    for i in range(limit):
        if stop.is_set() or (root / "PAUSE").exists():
            break
        path = folder / f"{i:07d}.json"
        new = not path.exists()
        if new:
            before = time.monotonic()
            client.usage.clear()
            row = propose(domain, seed + i, client, literal_json=True)
            replay(row, domain, seed+i, client)
            row.update(api_usage=dict(draft=dict(client.usage)), seconds=time.monotonic()-before)
            write(path, row)
        else:
            row = json.loads(path.read_text(encoding="utf8"))
            replay(row, domain, seed+i, client)
        usage.update(row["api_usage"]["draft"])
        elapsed += row["seconds"]
        drafts += any(call["role"] == "draft" for call in row.get("calls", []))
        reason = eligible(row, tok)
        reasons[reason] += 1
        if reason == "accepted":
            kept.append((row["pair"], row["sft"]))
        if new or i+1 == limit:
            progress = dict(world_trials=i+1, retained=len(kept), target=QUOTAS[domain], reasons=dict(reasons),
                            seconds=round(elapsed, 2), api_usage=dict(draft=dict(usage)), raw_drafts=drafts,
                            acceptance_per_draft=len(kept)/max(1, drafts))
            write(root / f"{domain}.progress.json", progress)
            print(domain, i+1, reason, len(kept), round(time.monotonic()-start, 1), flush=True)
        if len(kept) == QUOTAS[domain]:
            break
        if i+1 >= 64 and not kept:
            print(domain, "paused for zero yield after 64 worlds", flush=True)
            break
    return kept, dict(world_trials=sum(reasons.values()), retained=len(kept), raw_drafts=drafts,
                      reasons=dict(reasons), api_usage=dict(draft=dict(usage)), seconds=elapsed,
                      acceptance_per_draft=len(kept)/max(1, drafts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path("data/processed/cmdpo/local4060_v2"))
    ap.add_argument("--seed", type=int, default=32000000)
    ap.add_argument("--travel", type=int, default=20000)
    ap.add_argument("--retail", type=int, default=16000)
    args = ap.parse_args()
    root = args.out
    if not (0 < min(args.travel, args.retail) <= max(args.travel, args.retail) <= 1000000):
        ap.error("Invalid candidate budget")
    if not 0 <= args.seed < 2**31-3000000:
        ap.error("Invalid world seed")
    root.mkdir(parents=True, exist_ok=True)
    from filelock import FileLock
    from transformers import AutoTokenizer
    with FileLock(str(root / "generator.lock"), timeout=0):
        if (root / "manifest.json").exists():
            raise ValueError("Already finalized")
        tag = next(t for t in rpc("tags")["models"] if t["name"] == MODEL)
        if WEIGHTS not in rpc("show", {"model": MODEL})["modelfile"]:
            raise ValueError("Wrong model weights")
        here = Path(__file__).resolve().parent
        files = [Path(__file__), here/"prepare_rtmed.py", here/"audit_data.py",
                 here.parents[1]/"common/tongyi_judge.py", *sorted((here.parent/"cmdpo").glob("*.py")),
                 *sorted(TOK.glob("*.json"))]
        identity = dict(model=MODEL, weights=WEIGHTS, digest=tag["digest"], version=rpc("version")["version"],
                        options=OPTIONS, targets=QUOTAS, world_seed=args.seed, code=fingerprint_files(files))
        bind_run(root, identity)
        os.environ["TONGYI_JUDGE_CACHE"] = str(root / "local.sqlite3")
        tok = AutoTokenizer.from_pretrained(TOK, local_files_only=True)
        stop = threading.Event()
        def worker(domain):
            try:
                return stream(root, domain, args.seed, getattr(args, domain), tok, stop)
            except BaseException:
                stop.set()
                raise
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = dict(zip(QUOTAS, pool.map(worker, QUOTAS)))
        domains = {d: stats for d, (_, stats) in results.items()}
        complete = all(domains[d]["retained"] == n for d, n in QUOTAS.items())
        summary = dict(protocol="rtmed_v1", generation="rtmed_local4060_v2", world_seed=args.seed,
                       eval_counts=[179, 141], draft_model=MODEL, editor_model=MODEL, editor_thinking=False,
                       verifier="paper_order_v10", paired=False, domains=domains, target_reached=complete,
                       local_generation=identity, draft_budget=None)
        if not complete:
            write(root / "stats.json", summary)
            return
        from audit_data import audit
        stage = root / "validated"
        stage.mkdir(exist_ok=True)
        pairs, sft = zip(*(item for kept, _ in results.values() for item in kept))
        export(stage, summary, "minimal", list(sft), list(pairs))
        report = audit(stage, str(TOK), 4096)
        write(root / "audit.json", report)
        if not report["ok"]:
            raise RuntimeError("Final audit failed, see audit.json")
        for name in ("sft.jsonl", "pairs.jsonl", "eval.jsonl", "stats.json", "manifest.json"):
            (stage/name).replace(root/name)


if __name__ == "__main__":
    main()
