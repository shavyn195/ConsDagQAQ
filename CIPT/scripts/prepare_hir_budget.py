"""Freeze HIR prompts before training. No remote judge calls."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import random

import run_stage
import sys
sys.path[:0] = [str(run_stage.ROOT / s) for s in ("cmd-dpo", "cc-opd")]
from common.device_config import load_device_config
from common.modeling import load_tokenizer
from ccopd.hir import load_hir, split_rows, build_cf_instruction
from ccopd.ppo import encode_prompt
from cmdpo.data import set_chat_kwargs, write_jsonl


def select(rows, cfg, tok):
    budget = cfg.get("budget")
    limit = cfg.get("train.cc_opd.max_prompt_len")
    pool, old_eval = split_rows(rows)
    rng = random.Random(budget["hir_seed"])
    rng.shuffle(pool)
    key = lambda r: " ".join(r["prompt"].split())
    seen = {key(r) for r in old_eval}
    train, held = [], []
    remaining = Counter(budget["hir_quotas"])
    if sum(remaining.values()) != cfg.get("train.cc_opd.rollout_batch") * budget["student_steps"]:
        raise ValueError("Student must see exactly one shuffled pass")
    skipped = Counter()
    maximum = 0
    for r in pool:
        k = r["kind"]
        hold = k == "ifeval_like" and len(held) < budget["hir_eval"]
        if not hold and not remaining[k]:
            continue
        if key(r) in seen:
            skipped["duplicate"] += 1
            continue
        prompt = r["prompt"]
        views = [prompt]
        if not hold:
            views.extend(build_cf_instruction(prompt, r["criteria"], i) for i in range(len(r["criteria"])))
            if prompt in views[1:]:
                raise ValueError(f"Unchanged leave-one-out prompt: {r['id']}")
        size = max(len(encode_prompt(tok, v)) for v in views)
        if size > limit:
            skipped["overlength"] += 1
            continue
        maximum = max(maximum, size)
        seen.add(key(r))
        if hold:
            held.append(r)
        else:
            train.append(r)
            remaining[k] -= 1
        if not sum(remaining.values()) and len(held) == budget["hir_eval"]:
            break
    if sum(remaining.values()) or len(held) != budget["hir_eval"]:
        raise ValueError(f"Insufficient eligible prompts: {remaining}, held={len(held)}")
    if len({r["id"] for r in train + held}) != len(train + held):
        raise ValueError("Duplicate HIR IDs")
    rng.shuffle(train)
    return train, held, {"train": len(train), "eval": len(held), "source": len(rows),
        "train_kinds": dict(Counter(r["kind"] for r in train)), "eval_kind": "ifeval_like",
        "excluded_prior_eval": len(old_eval), "skipped_before_quota": dict(skipped),
        "max_prompt_including_loo": maximum, "seed": budget["hir_seed"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--device-config", required=True)
    parser.add_argument("--tokenizer", required=True)
    a = parser.parse_args()
    cfg = load_device_config(a.device_config)
    set_chat_kwargs(cfg)
    src = run_stage.ROOT / "data/raw/cc_opd/hir/HIR_trainv1.jsonl"
    train, held, stats = select(load_hir(src), cfg, load_tokenizer(a.tokenizer))
    stats["source_sha256"] = hashlib.sha256(src.read_bytes()).hexdigest()
    a.data.mkdir(exist_ok=True, parents=True)
    for name, part in [("train", train), ("eval", held), ("hir", train + held)]:
        write_jsonl(a.data / (name + ".jsonl"), part)
    (a.data / "eval_ids.json").write_text(json.dumps([r["id"] for r in held]), encoding="utf8")
    (a.data / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf8")
    print(json.dumps(stats))
