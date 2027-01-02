"""If S13 seed 0 fails the expansion screen, measure preference learning on training pairs.

No optimizer, no new generations, no development-set selection. Use the training
tokenizer, response mask, EOS, FP32 log-softmax and frozen SFT as reference.
"""

from collections import defaultdict
import gc
import json
import math
from pathlib import Path
from statistics import mean, median
import time

import cm_s13_follow as job
from cm_s13 import read, save, require, digest

LOG = job.LOG / "signals"


def group_report(pairs, gaps):
    require(
        len(gaps) >= 3 and all(len(v) == len(pairs) for v in gaps.values()),
        "incomplete scoring",
    )
    groups = defaultdict(list)
    for i, r in enumerate(pairs):
        positive = r["chosen"]["soft"] > r["rejected"]["soft"] and r["hard_ok"]
        for k in [
            "all",
            r["domain"],
            "positive_soft" if positive else "inactive_soft",
            r["domain"] + "/" + r["edit_kind"],
        ]:
            groups[k].append(i)
    report = {}
    for key, indices in groups.items():
        out = {"n": len(indices)}
        for arm, g in gaps.items():
            # Improvement in beta-scaled chosen-vs-rejected log odds over the SAME SFT.
            d = [0.1 * (g[i] - gaps["sft"][i]) for i in indices]
            rel = [0.1 * (g[i] - gaps["dpo_plain"][i]) for i in indices]
            out[arm] = dict(
                chosen_higher=sum(g[i] > 0 for i in indices),
                mean_delta=mean(d),
                median_delta=median(d),
                positive_delta=sum(x > 0 for x in d),
                mean_over_plain=mean(rel),
                median_over_plain=median(rel),
                above_plain=sum(x > 0 for x in rel),
                below_plain=sum(x < 0 for x in rel),
            )
        report[key] = out
    return report


def active():
    require(
        not any((p / "STOP").exists() for p in [LOG, job.LOG, job.src.LOG]), "paused"
    )
    require(not (job.src.SRC / "PAUSE").exists(), "data hold")


def score(arm, folder, pairs):
    import torch
    from cmdpo import data
    from cmdpo.train import _logps
    from common.device_config import load_device_config
    from common.modeling import load_peft, no_cache
    from common.runtime import autocast, set_seed

    cfg = load_device_config(str(job.src.CFG))
    set_seed(0)
    data.set_chat_kwargs(cfg)
    model, tok = load_peft(cfg, "cmd_dpo.backbone", folder, trainable=False)
    model.to("cuda").eval()
    gaps = []
    with torch.inference_mode(), no_cache(model), (LOG / (arm + ".jsonl")).open(
        "x"
    ) as out:
        for i, p in enumerate(pairs):
            if i % 32 == 0:
                active()
            if i % 200 == 0:
                print(arm, i, len(pairs), flush=True)
            enc = [
                data.encode_example(
                    tok, p["system_prompt"], p["query"], p[k]["text"], 4096
                )
                for k in ("chosen", "rejected")
            ]
            require(all(enc), "truncated pair")
            batch = {
                k: v.to("cuda") for k, v in data.collate(enc, tok.pad_token_id).items()
            }
            with autocast(cfg, "cuda"):
                w, l = _logps(model, batch).tolist()
            require(math.isfinite(w) and math.isfinite(l), "nonfinite")
            gaps.append(w - l)
            out.write(json.dumps(dict(id=p["id"], chosen=w, rejected=l)) + "\n")
    return gaps


def main():
    import fcntl

    require(not (LOG / "started.json").exists(), "one execution")
    save(LOG / "started.json", {"script": digest(Path(__file__))})
    deadline = time.monotonic() + 4 * 3600
    while not (job.LOG / "run.rc").exists():
        active()
        if (job.LOG / "decision.json").exists():
            try:
                if read(job.LOG / "decision.json")["expand"]:
                    print("Seed replication selected; no diagnostic scoring.")
                    return
            except json.JSONDecodeError:
                pass
        require(time.monotonic() < deadline, "timeout")
        time.sleep(15)
    require((job.LOG / "run.rc").read_text().strip() == "0", "follow failed")
    if read(job.LOG / "decision.json")["expand"]:
        return
    active()
    lock = Path("runs/rtx5090_v1/gpu.lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    job.check(job.ZERO)
    import torch

    require(
        torch.cuda.device_count() == 1 and "5090" in torch.cuda.get_device_name(), "GPU"
    )
    pairs = list(map(json.loads, (job.ZERO / "pairs.jsonl").read_bytes().splitlines()))
    require(len(pairs) == len({p["id"] for p in pairs}) == 1600, "training pairs")
    gaps = {}
    arms = read(job.LOG / "summary.json")["seed0"]
    for arm in job.FLAGS:
        if arm not in arms:
            continue
        active()
        base = arm in job.ARMS
        run = job.src.RUN if base else job.OUTPUT / "seed0"
        logs = job.src.LOG if base else job.LOG / "seed0"
        require(
            read(logs / (arm + ".trained.json"))["adapter"]
            == digest(run / arm / "adapter/adapter_model.safetensors"),
            "model drift",
        )
        gaps[arm] = score(arm, run / arm, pairs)
        gc.collect()
        torch.cuda.empty_cache()
        save(
            LOG / (arm + ".done"),
            dict(rows=len(gaps[arm]), sha256=digest(LOG / (arm + ".jsonl"))),
        )
    report = group_report(pairs, gaps)
    save(LOG / "report.json", report)
    print("Train-only diagnostics", report["all"], flush=True)


if __name__ == "__main__":
    main()
