"""Run one real optimizer update per control against existing seed-0 4060 SFT weights."""
import argparse
from pathlib import Path
import run_stage as rs

def commands(matched=False):
    demo = dict(rs.steps_for("demo", "rtx4060", True, 0))
    for line, subset in (
        ("cipt", ("cipt_dpo", "cipt_random_dpo", "cipt_cm_dpo", "cipt_noflip", "cipt_nopair", "cipt_nosft", "cipt_self_cc_opd")),
        ("cmdpo", ("cmdpo_dpo_plain", "cmdpo_cm_dpo_raw", "cmdpo_cm_dpo_nosoft")),
    ):
        formal = dict(rs.steps_for(line, "rtx4060", True, 0))
        sample = demo["cipt_train" if line == "cipt" else "cmdpo_dpo"]
        for name in subset:
            cmd = formal[name].copy()
            for arg in ("--run-root", "--data"):
                cmd[cmd.index(arg) + 1] = sample[sample.index(arg) + 1]
            if "--sft-lr" in sample:
                cmd.extend(["--sft-lr", sample[sample.index("--sft-lr") + 1]])
            cmd += ["--steps", "8" if matched else "1"]
            if "--label" not in cmd or cmd[cmd.index("--label")+1] != name.removeprefix("cmdpo_"):
                raise ValueError(name)
            if matched:
                index = cmd.index("--label") + 1
                cmd[index] = "matched_" + cmd[index]
            yield name, cmd

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--matched",action="store_true", help="8 updates in new matched_* directories")
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--logs", type=Path, default=rs.ROOT / "logs/demo_controls")
    args = parser.parse_args()
    jobs = dict(commands(args.matched))
    if args.only and set(args.only) - jobs.keys():
        parser.error("Unknown control")
    for name in args.only or jobs:
        logdir = (args.logs / "matched") if args.matched else args.logs
        if not rs.run(name, jobs[name], "demo_matched" if args.matched else "demo_controls", logdir, False, 0):
            raise SystemExit(1)
