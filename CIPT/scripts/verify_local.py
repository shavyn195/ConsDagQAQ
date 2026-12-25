"""Small network-free CM, CC and CIPT exercise of the real launchers, in separate run roots."""
import argparse
import run_stage as stage


def commands(lines, seed):
    for name, command in stage.steps_for("demo", "rtx4060", True, seed):
        if name.split("_")[0] not in lines:
            continue
        cmd = [s.replace("/rtx4060/demo_v3/", "/rtx4060/local_v11/").replace(
            "/rtx4060/demo/", "/rtx4060/local_v11/") for s in command]
        for flag in ("--data", "--out"):
            if flag in cmd:
                idx = cmd.index(flag) + 1
                cmd[idx] = cmd[idx].rsplit("/", 1)[0] + "/local_v11"
        if "--steps" in cmd:
            cmd[cmd.index("--steps")+1] = {"cmdpo_sft":"24","ccopd_teacher":"8"}.get(name, "1")
        yield name, cmd
    tuned = "cipt_tuned" in lines
    if tuned and "cipt_release" in lines:
        raise ValueError("Select one CIPT schedule per run")
    if tuned or "cipt_release" in lines:
        version = "local_v13" if tuned else "local_v12"
        py, dev = stage.PY, "hardware/rtx4060/device.yaml"
        src = f"data/processed/cipt/{version}/frozen"
        data = f"data/processed/cipt/{version}/release"
        root = f"runs/cipt/{version}/seed{seed}"
        yield "cipt_frozen_prepare", [py,"cipt/scripts/frozen_proposals.py","--device-config",dev,
              "--out",src,"--start","8310100","--n","30","--max-worlds","180"]
        yield "cipt_release_prepare", [py,"cipt/scripts/release_challenge.py","--data",src,"--out",data]
        for part,n in [("compiler",80),("sft",96 if tuned else 32),("cipt",18 if tuned else 8),("eval",1)]:
            yield "cipt_"+part, [py,"cipt/scripts/run_cipt.py","--device-config",dev,"--data",data,
                  "--run-root",root,"--stage",part,"--steps",str(n),"--sft-lr","0.00015",
                  "--constraints","predicted","--no-inv","--seed",str(seed),
                  *(["--preference-lr","0.00001"] if tuned else [])]
        if tuned:
            yield "cipt_noflip", [py,"cipt/scripts/run_cipt.py","--device-config",dev,"--data",data,
                  "--run-root",root,"--stage","cipt","--steps","18","--sft-lr","0.00015",
                  "--constraints","predicted","--no-inv","--seed",str(seed),"--preference-lr","0.00001",
                  "--no-flip","--label","cipt_noflip"]
            fresh = f"data/processed/cipt/{version}/fresh"
            out = root + "/challenge"
            yield "cipt_new_worlds", [py,"cipt/scripts/frozen_proposals.py","--device-config",dev,
                  "--out",fresh+"_src","--start","12270000","--n","24","--max-worlds","192"]
            yield "cipt_new_release", [py,"cipt/scripts/release_challenge.py","--data",fresh+"_src","--out",fresh]
            yield "cipt_compare", [py,"cipt/scripts/challenge.py","--device-config",dev,"--run-root",root,
                  "--training-data",data,"--eval-data",fresh,"--out",out,"--arms","planner_sft","cipt","cipt_noflip","--budgets","1"]
            yield "cipt_audit", [py,"cipt/scripts/audit_challenge.py","--folder",out,"--data",fresh,"--out",root+"/comparison.json"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lines", choices=["cmdpo","ccopd","cipt_release","cipt_tuned"], nargs="+", default=["cmdpo","ccopd"])
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    stage.ENV.pop("DEEPSEEK_API_KEY", None)
    stage.ENV.pop("DASHSCOPE_API_KEY", None)
    stage.ENV.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    tag = "local_v13" if "cipt_tuned" in args.lines else "local_v11"
    folder = stage.ROOT / "logs" / tag / f"seed{args.seed}"
    for name, cmd in commands(args.lines, args.seed):
        if not stage.run(name, cmd, tag, folder, False, args.seed):
            raise SystemExit(1)
