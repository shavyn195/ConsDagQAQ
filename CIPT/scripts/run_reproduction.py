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


def rtmed_protocol(path, paired):
    default = "rtmed_paired_v11" if paired else "rtmed_order_v11"
    if not path or not (Path(path)/"manifest.json").is_file():
        return default
    meta = json.loads((Path(path)/"manifest.json").read_text(encoding="utf8"))
    if meta["mode"] not in ("minimal","rewrite","feedback"):
        raise ValueError("Invalid editor")
    if meta.get("generation") in ("rtmed_strict_v13","rtmed_one_v13","rtmed_strict_v15","rtmed_one_v15"):
        return meta["generation"] + ("_paired" if paired else "_" + meta["mode"])
    return default if paired else default+"_"+meta["mode"]


def build_plan(device, seeds, lines, inference_python, backend, training_python=sys.executable, rtmed_data=None,
               frozen_cipt=False, challenge_worlds=0, coupled=False, paired_editors=False, cc_controls=False, full_hir=False):
    if rtmed_data and "cmdpo" not in lines:
        raise ValueError("--rtmed-data requires --lines cmdpo")
    if full_hir and "ccopd" not in lines:
        raise ValueError("--full-hir requires --lines ccopd")
    cc_version = "full_hir_v9" if full_hir else "table_teacher_v5"
    if paired_editors and ("cmdpo" not in lines or not rtmed_data):
        raise ValueError("--paired-editors requires --lines cmdpo and --rtmed-data")
    if cc_controls and "ccopd" not in lines:
        raise ValueError("--cc-controls requires --lines ccopd")
    if coupled and not challenge_worlds:
        raise ValueError("--coupled requires --challenge-worlds")
    if (frozen_cipt or challenge_worlds) and "cipt" not in lines:
        raise ValueError("Frozen G0 and challenge require --lines cipt")
    if challenge_worlds < 0 or challenge_worlds % 6:
        raise ValueError("Challenge size must be a multiple of six")
    jobs = []
    cipt_version = "compiled_sft_v12_frozen_v1" if frozen_cipt else "compiled_sft_v12"
    data_version = "frozen_typed_v12" if frozen_cipt else "bounded_edits_v12"
    ci_data = f"data/processed/cipt/{data_version}/{device}/experiment"
    challenge_data = f"data/processed/cipt/frozen_eval_v12/{device}/n{challenge_worlds}"

    def proposals(path, start, size):
        return [training_python, "cipt/scripts/frozen_proposals.py", "--device-config",
                f"hardware/{device}/device.yaml", "--out", path, "--start", str(start),
                "--n", str(size), "--max-worlds", str(size * 8)]
    protocol = rtmed_protocol(rtmed_data, paired_editors)
    for seed in seeds:
        for line in lines:
            for name, command in stage.steps_for(line, device, True, seed):
                if name.endswith("_prepare") and (seed != seeds[0] or (line == "cmdpo" and rtmed_data)):
                    continue
                if line == "ccopd" and full_hir:
                    if name.startswith("ccopd_eval"):
                        continue
                    command = [x.replace("/table_teacher_v5/", "/full_hir_v9/") for x in command]
                    if name == "ccopd_prepare":
                        command += ["--full-hir"]
                if line == "cipt" and frozen_cipt:
                    if name == "cipt_prepare":
                        command = proposals(ci_data, 1000000, 15000)
                    else:
                        command[command.index("--data")+1] = ci_data
                        command = [x.replace("/compiled_sft_v12/", f"/{cipt_version}/") for x in command]
                if line == "cmdpo" and rtmed_data:
                    command[command.index("--data") + 1] = Path(rtmed_data).as_posix()
                    command = [s.replace("runs/cmdpo/dual_domain_v11/", f"runs/cmdpo/{protocol}/") for s in command]
                jobs.append({"seed": seed, "name": name, "command": [training_python, *command[1:]]})
            if line == "cmdpo" and paired_editors:
                root = f"runs/cmdpo/{protocol}/{device}/experiment/seed{seed}"
                for arm in ("rewrite_cm_dpo", "rewrite_dpo_plain"):
                    common = [training_python, "cmd-dpo/scripts/run_cm_dpo.py", "--device-config",
                              f"hardware/{device}/device.yaml", "--data", (Path(rtmed_data) / "rewrite").as_posix(),
                              "--seed", str(seed), "--label", arm, "--run-root", root]
                    flags = ["--no-margin", "--no-soft"] if arm.endswith("plain") else []
                    # Same SFT reference and paired rejected trajectories for all four arms.
                    jobs.append({"seed": seed, "name": f"cmdpo_{arm}", "command": common + ["--stage", "dpo", *flags]})
                    jobs.append({"seed": seed, "name": f"cmdpo_eval_{arm}",
                                 "command": common + ["--stage", "eval", "--eval-adapter", f"{root}/{arm}"]})
            if line == "cipt" and challenge_worlds:
                if seed == seeds[0]:
                    jobs.append({"seed":seed, "name":"cipt_challenge_prepare",
                                 "command":proposals(challenge_data, 7000000, challenge_worlds)})
                root = f"runs/cipt/{cipt_version}/{device}/experiment/seed{seed}"
                variants = [("cipt_challenge", challenge_data, f"{root}/challenge_v1/n{challenge_worlds}")]
                if coupled:
                    derived = challenge_data + "_coupled"
                    if seed == seeds[0]:
                        jobs.append({"seed":seed, "name":"cipt_coupled_prepare",
                                     "command":[training_python,"cipt/scripts/coupled.py","--data",challenge_data,"--out",derived]})
                    variants.append(("cipt_coupled",derived,f"{root}/coupled_v1/n{challenge_worlds}"))
                for label,data,out in variants:
                    jobs.append({"seed":seed, "name":label,
                        "command":[training_python, "cipt/scripts/challenge.py", "--device-config",
                            f"hardware/{device}/device.yaml", "--run-root", root, "--training-data", ci_data,
                            "--eval-data", data, "--out", out, "--budgets", "1","4", "--arms", "planner_sft",
                            "cipt", "cipt_dpo", "cipt_cm_dpo", "cipt_self_cc_opd"]})
                    jobs.append({"seed":seed, "name":label+"_audit",
                        "command":[training_python, "cipt/scripts/audit_challenge.py", "--folder", out,
                                   "--data",data,"--out",f"{out}/audit.json"]})
                if coupled:
                    jobs.append({"seed":seed, "name":"cipt_compare_caps",
                        "command":[training_python, "cipt/scripts/audit_caps.py","--original",variants[0][2],
                                   "--stress",variants[1][2],"--data",derived,"--out",variants[1][2]+"/paired_caps.json"]})
            if line == "ccopd":
                root = f"runs/ccopd/{cc_version}/{device}/experiment/seed{seed}"
                arms = [("base", None), ("teacher", f"{root}/teacher"), ("cc_opd", f"{root}/distill_cc_opd"),
                        ("opd_3000", f"{root}/distill_opd_3000"), ("opd_6000", f"{root}/distill_opd")]
                if cc_controls:
                    path = f"data/processed/ccopd/{cc_version}/{device}/experiment"
                    for arm, kind, flags in [
                        ("grpo_cr", "teacher", ["--teacher-reward", "cr"]),
                        ("self_cc_opd", "distill", ["--skip-teacher"]),
                        ("topk_rkl", "distill", ["--topk-loss", "rkl"]),
                        ("topk_srkl", "distill", ["--topk-loss", "srkl"]),
                    ]:
                        adapter = root + "/" + (arm if kind == "teacher" else "distill_" + arm)
                        common = [training_python, "cc-opd/scripts/run_cc_opd.py", "--device-config",
                                  f"hardware/{device}/device.yaml", "--data", path, "--run-root", root, "--seed", str(seed)]
                        jobs.append({"seed": seed, "name": f"ccopd_{arm}", "command": common + ["--stage", kind, *flags]})
                        if not full_hir:
                            jobs.append({"seed": seed, "name": f"ccopd_eval_{arm}",
                                     "command": common + ["--stage", "eval", "--eval-label", arm, "--eval-adapter", adapter,
                                                        "--eval-model-key", "cc_opd." + ("teacher" if kind == "teacher" else "student")]})
                        arms.append((arm, adapter))
                benchmarks, model_key, samples, temperature = ("ifeval", "ifbench", "muldimif", "complexbench", "infobench", "followbench", "cfbench"), "cc_opd.student", "3", "0.6"
            elif line == "cmdpo":
                root = f"runs/cmdpo/dual_domain_v11/{device}/experiment/seed{seed}"
                if rtmed_data:
                    root = root.replace("dual_domain_v11", protocol)
                arms = [("base", None), ("sft", f"{root}/sft"), ("cm_dpo", f"{root}/cm_dpo"), ("dpo_plain", f"{root}/dpo_plain"),
                        ("cm_dpo_raw", f"{root}/cm_dpo_raw"), ("cm_dpo_nosoft", f"{root}/cm_dpo_nosoft")]
                if paired_editors:
                    arms += [(arm, f"{root}/{arm}") for arm in ("rewrite_cm_dpo", "rewrite_dpo_plain")]
                benchmarks, model_key, samples, temperature = ("travelplanner", "naturalplan", "planbench"), "cmd_dpo.backbone", "1", "0"
            else:
                continue
            for benchmark in benchmarks:
                for arm, adapter in arms:
                    args = ["scripts/evaluate_benchmarks.py", "--data", f"data/processed/benchmarks/official_eval_v6/{benchmark}.jsonl",
                            "--out", f"{root}/external/{benchmark}/{arm}", "--device-config", f"hardware/{device}/device.yaml",
                            "--model-key", "cc_opd.teacher" if arm in ("teacher", "grpo_cr") else model_key, "--samples", samples, "--temperature", temperature, "--seed", str(seed),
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
    ap.add_argument("--inference-python", help="Use the isolated vLLM environment when needed")
    ap.add_argument("--training-python", default=sys.executable)
    ap.add_argument("--plan", type=Path, default=Path("runs/reproduction_plan.json"))
    ap.add_argument("--rtmed-data", type=Path, help="Use completed verified Qwen RT-MED dataset instead of procedural control")
    ap.add_argument("--paired-editors", action="store_true", help="Add both full rewrite controls with one shared SFT")
    ap.add_argument("--full-hir", action="store_true", help="Train on HIR without an internal holdout. External evaluations only.")
    ap.add_argument("--cc-controls", action="store_true", help="Add GRPO-CR, self-CC-OPD and teacher-top32 RKL/SRKL")
    ap.add_argument("--frozen-cipt", action="store_true", help="Use frozen LM proposals for all training worlds")
    ap.add_argument("--challenge-worlds", type=int, default=0, help="Separate frozen-G0 challenge size, multiple of 6")
    ap.add_argument("--coupled", action="store_true", help="Also stress tighter shared limits on the same challenge split")
    ap.add_argument("--preflight-only", action="store_true")
    ap.add_argument("--execute", action="store_true")
    args = ap.parse_args()
    if args.execute and args.preflight_only:
        ap.error("Choose either preflight or execution")
    if not args.inference_python:
        from common.device_config import load_device_config
        cfg = load_device_config(args.device)
        args.inference_python = (cfg.get("inference.vllm.python", default=args.training_python)
                                 if args.backend == "vllm" else args.training_python)
    if len(set(args.lines)) != len(args.lines):
        ap.error("Duplicate experiment lines")
    if len(set(args.seeds)) != len(args.seeds) or any(s < 0 for s in args.seeds):
        ap.error("Seeds must be unique nonnegative integers")
    jobs = build_plan(args.device, args.seeds, args.lines, args.inference_python, args.backend, args.training_python, args.rtmed_data, args.frozen_cipt, args.challenge_worlds, args.coupled, args.paired_editors, args.cc_controls, args.full_hir)
    from validate_matrix import validate_jobs
    validation = validate_jobs(jobs)
    payload = {"plan_validation": validation, "request": "execute" if args.execute else ("preflight" if args.preflight_only else "plan_only"),
               "protocols": {"cmdpo": "dual_domain_v11", "ccopd": "table_teacher_v5", "cipt": "compiled_sft_v12"},
               "seeds": args.seeds, "data_seed": 0, "jobs": jobs,
               "cmdpo_data": args.rtmed_data.as_posix() if args.rtmed_data else "procedural control",
               "substitutions": ["Qwen + LoRA", "Qwen-Max / DeepSeek judge", "local stratified PlanBench/NaturalPlan IDs",
                                 "bounded workflow, frozen SFT self-CC-OPD", "HF rollouts on one GPU"]}
    if "cipt" not in args.lines:
        payload["substitutions"] = [s for s in payload["substitutions"] if "workflow" not in s]
    if args.lines == ["cipt"]:
        payload["substitutions"] = ["Qwen + LoRA", "bounded workflow, frozen SFT self-CC-OPD",
                                    "HF rollouts on one GPU"]
        payload.pop("cmdpo_data")
    if args.rtmed_data and args.rtmed_data.is_dir() and (args.rtmed_data / "manifest.json").exists():
        manifest = json.loads((args.rtmed_data / "manifest.json").read_text(encoding="utf8"))
        payload["cmdpo_world_seed"] = manifest.get("world_seed",0)
        payload["cmdpo_selection"] = ("paired_intersection" if manifest.get("paired") else manifest["mode"])
    payload["protocols"] = {k:v for k,v in payload["protocols"].items() if k in args.lines}
    if args.frozen_cipt:
        payload["protocols"]["cipt"] = "compiled_sft_v12_frozen_v1"
    if args.challenge_worlds:
        payload["challenge_worlds"] = args.challenge_worlds
        payload["coupled"] = args.coupled
    if "ccopd" in args.lines:
        if args.full_hir:
            payload["protocols"]["ccopd"] = "full_hir_v9"
        payload["ccopd_trajectories_per_seed"] = {"grpo": 500 * 64 * 8, "cc_opd": 1500 * 128 * 8,
                                                "vanilla_opd_including_3000": 6000 * 128 * 8}
        if args.cc_controls:
            payload["ccopd_trajectories_per_seed"].update(grpo_cr=500 * 64 * 8,
                **{k: 1500 * 128 * 8 for k in ("self_cc_opd", "topk_rkl", "topk_srkl")})
        total = sum(payload["ccopd_trajectories_per_seed"].values()) * len(args.seeds)
        print(f"CC training alone schedules {total:,} trajectories before external evaluations and CIPT.")
    if args.rtmed_data:
        payload["rtmed_manifest_present"] = (args.rtmed_data / "manifest.json").is_file()
        if args.paired_editors:
            payload["rewrite_manifest_present"] = (args.rtmed_data / "rewrite" / "manifest.json").is_file()
        payload["protocols"]["cmdpo"] = rtmed_protocol(args.rtmed_data, args.paired_editors)
    args.plan.parent.mkdir(parents=True, exist_ok=True)
    args.plan.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(jobs)} jobs, seeds={args.seeds}; plan: {args.plan}; execution={args.execute}")
    if args.execute or args.preflight_only:
        from preflight_matrix import check
        check(args)
        if args.preflight_only:
            return 0
        for job in jobs:
            log_dir = stage.ROOT / "logs/reproduction_matrix" / f"seed{job['seed']}" / time.strftime("%Y%m%d-%H%M%S")
            if not stage.run(job["name"], job["command"], "reproduction_matrix", log_dir, False, job["seed"]):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
