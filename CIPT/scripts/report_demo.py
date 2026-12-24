"""Verify local training artifacts and summarize the small demo without prompt text or credentials."""
import argparse
import ast
import json
import math
from pathlib import Path
import re
from run_stage import ROOT, steps_for, expected_outputs
from demo_controls import commands


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def training(log, run, steps):
    import torch
    text = log.read_text(encoding="utf8")
    metrics = [(int(n), ast.literal_eval(values)) for n, values in
               re.findall(r"\] step (\d+) (\{[^\n]*\})", text)]
    grad = [float(v["grad_norm"]) for _, v in metrics]
    if not grad or metrics[-1][0] != steps or not all(map(math.isfinite, grad)) or max(grad) <= 0:
        raise ValueError(f"Unexpected or absent gradient signal: {log}")
    state = torch.load(run / "trainer_state.pt", map_location="cpu", weights_only=False)
    if state["step"] != steps or not (run / "adapter/adapter_model.safetensors").stat().st_size:
        raise ValueError(f"Wrong checkpoint: {run}")
    return {"steps": steps, "logged_steps": len(grad), "steps_nonzero_grad": sum(g>0 for g in grad),
            "last_grad_norm": grad[-1], "max_grad_norm": max(grad)}


def summarize(logs, controls, external):
    jobs = dict(steps_for("demo", "rtx4060", True, 0))
    result = {"purpose": "RTX 4060 seed 0 functional demo only. Qwen3-0.6B pretrained, LoRA r8. Not formal scores.",
              "training": {}, "extra_one_update_controls": {}, "external": {}}
    for name, cmd in jobs.items():
        files = expected_outputs(name, cmd)
        if not files or not all(p.is_file() and p.stat().st_size for p in files):
            raise FileNotFoundError(f"Incomplete {name} artifacts")
        if "--steps" in cmd:
            logfile = next(path / (name + ".log") for path in logs if (path / (name + ".log")).exists())
            result["training"][name] = training(logfile, files[0].parent, int(cmd[cmd.index("--steps") + 1]))
    for name, cmd in commands():
        run = expected_outputs(name, cmd)[0].parent
        result["extra_one_update_controls"][name] = training(controls / (name + ".log"), run, 1)
    def root(name):
        cmd = jobs[name]
        return ROOT / cmd[cmd.index("--run-root")+1]
    cm = root("cmdpo_eval")
    cc = root("ccopd_eval")
    ci = root("cipt_eval")
    result["cm"] = {arm:read(cm / f"cm_dpo/eval_{arm}.json")["metrics"] for arm in ("base","sft","cm_dpo")}
    for arm in ("base","teacher","cc_opd","opd_vanilla"):
        result.setdefault("cc", {})[arm] = {k:v for k,v in read(cc / f"eval_{arm}.json").items() if k != "rows"}
    result["cc_teacher_judge"] = read(cc / "teacher/experiment.identity.json")["judge"]
    result["compiler"] = read(ci / "compiler_metrics.json")
    result["symbolic"] = {view: read(ci / f"eval/symbolic_{view}.json")["forms"] for view in ("gold", "predicted")}
    result["retained"] = read(ci / "retention.json")
    for arm in ("planner_sft","cipt"):
        for view in ("gold","predicted"):
            base = ci / "eval" / f"{arm}_{view}"
            pref = read(base.with_suffix(".json"))
            gen = read(Path(str(base)+"_generated.json"))
            result.setdefault("cipt", {})[base.name] = {"preference":pref["forms"], "generated":gen["forms"]}
    for p in sorted(external.glob("*/metrics.json")):
        m = read(p)
        result["external"][p.parent.name] = {k:m[k] for k in ("n_prompts","n_missing","judge_parse_failures","n_samples") if k in m}
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", type=Path, required=True, nargs="+", help="Most recent training logs first")
    ap.add_argument("--controls", type=Path, default=ROOT / "logs/demo_controls")
    ap.add_argument("--external", type=Path, default=ROOT / "runs/demo_external_v7")
    ap.add_argument("--out", type=Path, default=ROOT / "runs/demo_report.json")
    args = ap.parse_args()
    result = summarize(args.logs, args.controls, args.external)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(f"Verified {len(result['training'])} training stages, {len(result['extra_one_update_controls'])} "
          f"controls and {len(result['external'])} external smoke runs")
