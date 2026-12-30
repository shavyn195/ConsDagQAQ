"""Regrade greedy dev answers deterministically, then measure group reward sparsity on CPU."""
import argparse
from collections import Counter
import json
from math import comb
from pathlib import Path
import time

from teacher_dev import save, summarize
from common.provenance import bind_run, fingerprint_files


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def summarize_rewards(rows):
    stats = {}
    for item in rows:
        values = item["rewards"]
        if len(values) != 8 or not set(values) <= {0, 1}:
            raise ValueError("Need exactly eight binary outcomes per prompt")
        successes = sum(values)
        z = stats.setdefault(item["kind"], Counter())
        # Mean over all 70 four-element subsets, including the recorded first four.
        z.update(prompts=1, responses=8, passed=successes, all_fail=int(successes == 0),
                 all_pass=int(successes == 8), mixed8=int(0 < successes < 8),
                 first4_mixed=int(0 < sum(values[:4]) < 4),
                 mixed4_subsets=comb(8, 4) - comb(successes, 4) - comb(8-successes, 4),
                 truncated=sum(item["truncated"]))
    return {k: dict(z, mixed4_fraction=z["mixed4_subsets"] / (70*z["prompts"]),
                    mixed8_fraction=z["mixed8"]/z["prompts"]) for k, z in stats.items()}


def regrade(dev, rows, out, grade):
    scores = {}
    for arm in ("base", "25", "50", "75", "100"):
        generated = read(dev / f"{arm}.json")
        if [r["id"] for r in generated] != [r["id"] for r in rows]:
            raise ValueError("Incomplete or unpaired dev answers")
        scores[arm] = []
        for r, q in zip(generated, rows):
            text = r["response"].rsplit("</think>", 1)[-1].strip()
            checked = grade(text, q["ground_truth"], q["kind"], prompt=q["prompt"])
            if not checked:
                raise ValueError(f"Unsupported dev row {q['id']}")
            scores[arm].append({"id": q["id"], "pass": checked, "truncated": r["truncated"]})
    save(out / "fixed_scores.json", scores)
    save(out / "paired_summary.json", summarize(scores))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dev", type=Path, default=Path("runs/teacher_dev_v1/seed0"))
    ap.add_argument("--out", type=Path, default=Path("runs/teacher_signal_v1/seed0"))
    ap.add_argument("--regrade-only", action="store_true")
    args = ap.parse_args()
    import torch
    from common.device_config import load_device_config
    from common.runtime import set_seed
    from common.modeling import load_peft
    from cmdpo.data import set_chat_kwargs
    from ccopd.verifier import check_response
    from ccopd.ppo import rollout
    from ccopd.grpo import PAPER_TEACHER
    torch.set_num_threads(8)
    set_seed(0)
    cfg = load_device_config("hardware/rtx5090/device.yaml")
    cfg.raw["hardware"].update(device="cpu", require_gpu=False)
    set_chat_kwargs(cfg)
    settings = cfg.get("train.cc_opd")
    dev, out = args.dev, args.out
    rows = read(dev / "development.json")
    if not rows or any(r["kind"] != "ifeval_like" for r in rows):
        raise ValueError("Only fixed rule-checkable development prompts are eligible")
    adapter = Path("runs/rtx5090_v1/main/ccopd/seed0/teacher/adapter")
    files = [dev / "development.json", dev / "experiment.identity.json", Path(__file__),
             adapter / "adapter_model.safetensors", adapter / "adapter_config.json"]
    files.extend(dev / f"{arm}.json" for arm in ("base", "25", "50", "75", "100"))
    if not all(f.is_file() for f in files):
        raise ValueError("Wait for all five dev arms to finish")
    bind_run(out, dict(files=fingerprint_files(files), cfg=cfg.raw, group=8, seed=5090,
                       torch=str(torch.__version__), sampling=PAPER_TEACHER))
    regrade(dev, rows, out, check_response)
    if args.regrade_only:
        return
    model, tok = load_peft(cfg, "cc_opd.teacher", str(adapter), trainable=False)
    reports = []
    for i, q in enumerate(rows):
        dest = out / f"group_{i:04}.json"
        if not dest.exists():
            start = time.monotonic()
            set_seed(5090+i)
            samples = rollout(cfg, model, tok, [q], 8, temperature=PAPER_TEACHER["temperature"],
                              top_p=PAPER_TEACHER["top_p"], top_k=PAPER_TEACHER["top_k"],
                              max_new_tokens=settings["teacher_response_len"])
            if len(samples) != 8:
                raise ValueError("Incomplete group")
            texts = [tok.decode(s["response_ids"], skip_special_tokens=True) for s in samples]
            rewards = [int(check_response(t.rsplit("</think>", 1)[-1].strip(), q["ground_truth"],
                                         q["kind"], prompt=q["prompt"])["pass_all"]) for t in texts]
            save(dest, dict(id=q["id"], kind=q["kind"], responses=texts, rewards=rewards,
                            truncated=[tok.eos_token_id not in s["response_ids"] for s in samples]))
            print(i+1, "/", len(rows), round(time.monotonic()-start, 1), "seconds", flush=True)
        item = read(dest)
        if item["id"] != q["id"]:
            raise ValueError("Group mismatch")
        reports.append(item)
        save(out / "group_summary.json", summarize_rewards(reports))


if __name__ == "__main__":
    main()
