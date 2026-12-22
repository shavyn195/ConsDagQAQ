#!/usr/bin/env python
"""Materialize/execute three-seed runs and connected external evaluation arms.

Default only writes a reviewable plan. --execute follows the same logged,
fail-fast runner as run_stage.py; it does not manufacture missing results.
"""
import argparse
import json
from pathlib import Path
import sys
import time

import run_stage as stage


def build_plan(device, seeds, lines, inference_python, backend, training_python=sys.executable):
    jobs = []
    for seed in seeds:
        for line in lines:
            for name, command in stage.steps_for(line, device, True, seed):
                jobs.append({"seed": seed, "name": name, "command": [training_python, *command[1:]]})
            if line == "ccopd":
                root = f"runs/ccopd/table_teacher_v4/{device}/experiment/seed{seed}"
                arms = [("base", None), ("teacher", f"{root}/teacher"), ("cc_opd", f"{root}/distill_cc_opd"),
                        ("opd_3000", f"{root}/distill_opd_3000"), ("opd_6000", f"{root}/distill_opd")]
                benchmarks, model_key, samples, temperature = ("ifeval", "ifbench", "muldimif"), "cc_opd.student", "3", "0.6"
            elif line == "cmdpo":
                root = f"runs/cmdpo/dual_domain_v4/{device}/experiment/seed{seed}"
                arms = [("base", None), ("sft", f"{root}/sft"), ("cm_dpo", f"{root}/cm_dpo"), ("dpo_plain", f"{root}/dpo_plain")]
                benchmarks, model_key, samples, temperature = ("naturalplan",), "cmd_dpo.backbone", "1", "0"
            else:
                continue
            for benchmark in benchmarks:
                for arm, adapter in arms:
                    args = ["scripts/evaluate_benchmarks.py", "--data", f"data/processed/benchmarks/official_eval_v1/{benchmark}.jsonl",
                            "--out", f"{root}/external/{benchmark}/{arm}", "--device-config", f"hardware/{device}/device.yaml",
                            "--model-key", model_key, "--samples", samples, "--temperature", temperature, "--seed", str(seed),
                            "--backend", backend]
                    if adapter:
                        args += ["--adapter", adapter]
                    jobs += [{"seed": seed, "name": f"{line}_{benchmark}_{arm}_generate",
                              "command": [inference_python, *args, "--stage", "generate"]},
                             {"seed": seed, "name": f"{line}_{benchmark}_{arm}_score",
                              "command": [training_python, *args, "--stage", "score"]}]
    return jobs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", choices=["a800", "local4080", "rtx4060"], default="a800")
    ap.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    ap.add_argument("--lines", choices=["cmdpo", "ccopd", "cipt"], nargs="+", default=["cmdpo", "ccopd", "cipt"])
    ap.add_argument("--backend", choices=["vllm", "hf"], default="vllm")
    ap.add_argument("--inference-python", default=sys.executable, help="Use the isolated vLLM environment when needed")
    ap.add_argument("--training-python", default=sys.executable)
    ap.add_argument("--plan", type=Path, default=Path("runs/reproduction_plan.json"))
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if len(set(args.seeds)) != len(args.seeds) or any(s < 0 for s in args.seeds):
        ap.error("Seeds must be unique nonnegative integers")
    jobs = build_plan(args.device, args.seeds, args.lines, args.inference_python, args.backend, args.training_python)
    payload = {"protocols": {"cmdpo": "dual_domain_v4", "ccopd": "table_teacher_v4", "cipt": "compiled_sft_v6"},
               "seeds": args.seeds, "data_seed": 0, "jobs": jobs,
               "not_connected": ["TravelPlanner official database/adapter", "PlanBench author split/VAL",
                                 "ComplexBench/InfoBench/FollowBench/CFBench official LLM judges",
                                 "CIPT same-workflow baseline and mechanism controls"]}
    args.plan.parent.mkdir(parents=True, exist_ok=True)
    args.plan.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(jobs)} jobs, seeds={args.seeds}; plan: {args.plan}; execution={args.execute}")
    if args.execute:
        for job in jobs:
            log_dir = stage.ROOT / "logs/reproduction_matrix" / f"seed{job['seed']}" / time.strftime("%Y%m%d-%H%M%S")
            if not stage.run(job["name"], job["command"], "reproduction_matrix", log_dir, False, job["seed"]):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
