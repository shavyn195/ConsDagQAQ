"""Validate the planned dependency order without starting training or calling an API."""
from run_stage import ROOT, expected_outputs


def validate_jobs(jobs):
    seen, produced, generations = set(), {}, {}
    for job in jobs:
        name, cmd, seed = job["name"], job["command"], job["seed"]
        def arg(flag, default=None):
            return cmd[cmd.index(flag)+1] if flag in cmd else default

        def need(path):
            if path not in produced:
                raise ValueError(f"{name} needs an earlier producer of {path}")

        def model(path):
            folder = ROOT / path
            if f"seed{seed}" not in folder.parts:
                raise ValueError(f"{name} crosses seeds: {folder}")
            need(folder / "adapter/adapter_model.safetensors")

        if (seed, name) in seen or not (ROOT / cmd[1]).is_file():
            raise ValueError(f"Duplicate job or missing script: {seed} {name}")
        seen.add((seed, name))
        outputs = expected_outputs(name, cmd)
        if not outputs:
            raise ValueError(f"No output contract for {name}")
        stage = arg("--stage")
        if "--seed" in cmd and int(arg("--seed")) != (0 if name.endswith("_prepare") else seed):
            raise ValueError(f"Unexpected seed for {name}")
        for flag in ("--eval-adapter", "--adapter", "--source"):
            if arg(flag) and arg(flag) != "base":
                model(arg(flag))
        if arg("--run-root"):
            root = ROOT / arg("--run-root")
            if f"seed{seed}" not in root.parts:
                raise ValueError(f"Wrong run directory for {name}")
            if stage == "dpo":
                model(root / "sft")
            if stage == "distill" and "--skip-teacher" not in cmd:
                model(root / ("grpo_cr" if arg("--distill-teacher") == "cr" else "teacher"))
            if cmd[1].endswith("run_cc_opd.py"):
                need(ROOT / arg("--data") / "train.jsonl")
            if cmd[1].endswith("run_cm_dpo.py") and stage == "eval" and not arg("--eval-adapter"):
                model(root / "sft")
                model(root / arg("--label", "cm_dpo"))
            if cmd[1].endswith("run_cipt.py") and stage != "prepare":
                need(ROOT / arg("--data") / "pairs.jsonl")
                if stage in ("sft","cipt","eval"):
                    model(root / "compiler")
                if stage in ("cipt","eval"):
                    model(root / "planner_sft")
                if stage == "eval":
                    model(root / arg("--label", "cipt"))
            if name in ("cipt_challenge", "cipt_coupled"):
                for flag in ("--training-data", "--eval-data"):
                    need(ROOT / arg(flag) / "pairs.jsonl")
                model(root / "compiler")
                for arm in cmd[cmd.index("--arms")+1:]:
                    model(root / arm)
        if name == "ccopd_opd_saturate":
            model(ROOT / arg("--run-root") / "distill_opd_3000")
        if stage in ("generate", "score"):
            key = (seed, arg("--out"))
            if stage == "generate":
                generations[key] = cmd[1:-2]
            elif generations.pop(key, None) != cmd[1:-2]:
                raise ValueError(f"Mismatch between generation and scoring for {name}")
        for path in outputs:
            if path in produced and (produced[path], name) != ("ccopd_opd_vanilla","ccopd_opd_saturate"):
                raise ValueError(f"Output collision: {name} and {produced[path]} at {path}")
            produced[path] = name
    if generations:
        raise ValueError("Unscored generation jobs remain")
    return {"jobs":len(seen), "unique_artifacts":len(produced), "ok":True}
