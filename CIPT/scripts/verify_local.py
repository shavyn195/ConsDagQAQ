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
    if "cipt_release" in lines:
        py, dev = stage.PY, "hardware/rtx4060/device.yaml"
        src = "data/processed/cipt/local_v11/frozen"
        data = "data/processed/cipt/local_v11/release"
        root = f"runs/cipt/local_v11/seed{seed}"
        yield "cipt_frozen_prepare", [py,"cipt/scripts/frozen_proposals.py","--device-config",dev,
              "--out",src,"--start","8310100","--n","30","--max-worlds","180"]
        yield "cipt_release_prepare", [py,"cipt/scripts/release_challenge.py","--data",src,"--out",data]
        for part,n in [("compiler",80),("sft",32),("cipt",8),("eval",1)]:
            yield "cipt_"+part, [py,"cipt/scripts/run_cipt.py","--device-config",dev,"--data",data,
                  "--run-root",root,"--stage",part,"--steps",str(n),"--sft-lr","0.00015",
                  "--constraints","predicted","--no-inv","--seed",str(seed)]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--lines", choices=["cmdpo","ccopd","cipt_release"], nargs="+", default=["cmdpo","ccopd"])
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()
    stage.ENV.pop("DEEPSEEK_API_KEY", None)
    stage.ENV.pop("DASHSCOPE_API_KEY", None)
    stage.ENV.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    folder = stage.ROOT / "logs/local_v11" / f"seed{args.seed}"
    for name, cmd in commands(args.lines, args.seed):
        if not stage.run(name, cmd, "local_v11", folder, False, args.seed):
            raise SystemExit(1)
