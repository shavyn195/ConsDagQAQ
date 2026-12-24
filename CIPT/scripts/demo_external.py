"""Local inference and scoring on the first item of each suite. No paid calls by default."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import run_stage as rs

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-judges", action="store_true", help="Also test four Qwen-Max evaluation suites")
    ap.add_argument("--root", type=Path, default=Path("runs/demo_external_v11"))
    args = ap.parse_args()
    data = rs.ROOT / "data/processed/benchmarks/official_eval_v6"
    suites = ["ifeval", "ifbench", "muldimif", "planbench", "naturalplan", "travelplanner"]
    if args.with_judges:
        suites += ["infobench", "followbench", "complexbench", "cfbench"]
    for suite in suites:
        cc = suite not in ("planbench", "naturalplan", "travelplanner")
        model = "cc_opd.student" if cc else "cmd_dpo.backbone"
        adapter = ("runs/ccopd/table_teacher_v5/rtx4060/local_v11/seed0/distill_cc_opd" if cc else
                   "runs/cmdpo/dual_domain_v11/rtx4060/local_v11/seed0/cm_dpo")
        root = rs.ROOT / args.root / suite
        root.mkdir(parents=True, exist_ok=True)
        path = root / "one.jsonl"
        with (data / (suite + ".jsonl")).open(encoding="utf8") as f:
            path.write_text(f.readline(), encoding="utf8", newline="\n")
        cmd = [sys.executable, "scripts/evaluate_benchmarks.py", "--data", str(path), "--out", str(root),
               "--model-key", model, "--adapter", adapter, "--device-config", "hardware/rtx4060/device.yaml",
               "--backend", "hf", "--max-tokens", "96", "--samples", "1", "--temperature", "0", "--seed", "0"]
        with (root / "run.log").open("w", encoding="utf8") as log:
            subprocess.run(cmd, cwd=rs.ROOT, env=rs.ENV, stdout=log, stderr=subprocess.STDOUT, check=True)
        metrics = json.loads((root / "metrics.json").read_text(encoding="utf8"))
        print(suite, "scored", metrics["n_expected_outputs"], "missing", metrics["n_missing"], flush=True)
