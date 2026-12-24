"""Optional G0 construction. Frozen base LM, five typed choices, no access to the interventions."""
import argparse
from collections import Counter
import json
from pathlib import Path
import random

import _bootstrap
import torch
from common.device_config import load_device_config
from common.modeling import load_causal_lm
from common.preflight import preflight
from common.provenance import bind_run, fingerprint_files
from common.runtime import set_seed
from cmdpo.data import prompt_ids, set_chat_kwargs, write_jsonl
from ciptlib.pairs import INTERVENTIONS, build_pair
from ciptlib.world import make_world, STAGES, world_summary

PROTOCOL = "frozen_typed_proposal_v1"


@torch.inference_mode()
def propose(cfg, model, tok, seed):
    """Sample A/B under the frozen model restricted to the current stage's two tools."""
    world = make_world(seed)
    choices, inputs = [], []
    for stage in STAGES:
        names = [f"{stage}_a", f"{stage}_b"]
        random.Random(f"order:{seed}:{stage}").shuffle(names)
        choices.append(names)
        prompt = (world_summary(world) + "\nGoal: " + world["goal"] + "\nWorkflow: " + ", ".join(STAGES)
                  + f"\nPick a default for the {stage} stage. Balance time and cost. "
                  + f"A = {names[0]}, B = {names[1]}. Reply with only the single letter A or B.")
        inputs.append(prompt_ids(tok, "Propose a functional reporting workflow.", prompt))
    ids = [tok.encode(c, add_special_tokens=False) for c in ("A","B")]
    if any(len(x) != 1 for x in ids) or ids[0] == ids[1]:
        raise ValueError("A and B must be distinct single tokens")
    tok.padding_side = "left"
    enc = tok.pad({"input_ids":inputs}, padding=True, return_tensors="pt").to(cfg.resolve_device())
    logits = model(**enc, use_cache=False, logits_to_keep=1).logits[:, -1, [a[0] for a in ids]]
    if not torch.isfinite(logits).all():
        raise FloatingPointError("Non-finite proposal score")
    prob = logits.float().softmax(-1)[:,0].tolist()
    workflow = [names[int(random.Random(f"sample:{seed}:{stage}").random() >= p)]
                for names, stage, p in zip(choices, STAGES, prob)]
    return {"seed":seed, "choices":choices, "prob_A":prob, "baseline":workflow}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device-config", required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--start", type=int, required=True)
    ap.add_argument("--n", type=int, required=True)
    ap.add_argument("--max-worlds", type=int, required=True)
    a = ap.parse_args()
    if a.n < 6 or a.n % 6 or a.start < 0 or a.max_worlds < a.n:
        ap.error("Need a multiple of six pairs, a nonnegative start and a finite sufficient world budget")
    cfg = load_device_config(a.device_config)
    set_chat_kwargs(cfg)
    set_seed(0)
    preflight(cfg, "frozen_g0")
    out = a.out
    path = Path(cfg.model_path("cipt.planner"))
    if (out / "pairs.jsonl").exists() and not (out / "experiment.identity.json").exists():
        raise ValueError("Refusing to overwrite another dataset")
    bind_run(out, {"protocol": PROTOCOL, "start":a.start, "n":a.n, "config":cfg.raw,
        "model": fingerprint_files([path / "config.json", path / "tokenizer.json", *sorted(path.glob("model*.safetensors"))]),
        "source":fingerprint_files([Path(__file__), *[Path(__file__).parents[1]/"ciptlib"/f
                                   for f in ("world.py", "pairs.py", "edits.py")]])})
    cache = out / "proposals"
    cache.mkdir(exist_ok=True)
    records, dropped, model = [], Counter(), None
    for seed in range(a.start, a.start+a.max_worlds):
        dest = cache / f"{seed}.json"
        if dest.is_file():
            row = json.loads(dest.read_text(encoding="utf8"))
        else:
            if model is None:
                model, tok = load_causal_lm(cfg, "cipt.planner")
                model.to(cfg.resolve_device()).eval().requires_grad_(False)
            row = propose(cfg, model, tok, seed)
            tmp = dest.with_suffix(".part")
            tmp.write_text(json.dumps(row), encoding="utf8")
            tmp.replace(dest)
        if row["seed"] != seed:
            raise ValueError("Cached world mismatch")
        kind = INTERVENTIONS[len(records)%6]
        r = build_pair(seed, kind, proposal=row["baseline"])
        if "discard" in r:
            dropped[kind+"/"+r["discard"]] += 1
            continue
        if row["baseline"] != r["baseline"]:
            raise ValueError("Baseline changed during labeling")
        r["proposal_source"] = PROTOCOL
        records.append(r)
        if len(records) == a.n:
            break
    stats = {"protocol":PROTOCOL, "kept":len(records), "target":a.n, "start":a.start,
             "last_attempt":seed, "discarded":dict(dropped), "by_kind":dict(Counter(r["kind"] for r in records)),
             "unique_baselines":len({tuple(r["baseline"]) for r in records})}
    write_jsonl(out/"stats.json",[stats])
    print(json.dumps(stats))
    if len(records) < a.n:
        raise SystemExit("Proposal budget exhausted. No partial dataset finalized.")
    write_jsonl(out/"pairs.part", records)
    (out/"pairs.part").replace(out/"pairs.jsonl")


if __name__=="__main__":
    main()
