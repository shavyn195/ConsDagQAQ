"""Bounded S6 replication. Keep the original 1,600-pair profile immutable."""
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import time
import yaml

sys.path.insert(0,str(Path("scripts").resolve()))
import run_5090 as matrix
from common.provenance import bind_run, fingerprint_files

DATA = Path("data/processed/rtx5090_v1/rtmed_s6_1050")
LOG = Path("logs/rtx5090_v1/rtmed_s6_1050")
MANIFEST = "275b60beafbe4db039c97fa93c7e9b2bfa690ec930be9f6444e09e185f93abb5"
CONF = LOG/"rtx5090/device.yaml"
LOCK = matrix.ROOT/"gpu.lock"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def guard():
    flags = [LOG/"STOP",DATA/"PAUSE",LOG.parent/"launch/STOP_AFTER_PHASE",LOG.parent/"launch/dual.cancel"]
    flags += [Path("data/processed/cmdpo")/("rtmed5090_"+s)/"PAUSE" for s in ("v1","s1","s2","s3","s4","s5","s6")]
    require(not any(f.exists() for f in flags),"Paused")
    require(shutil.disk_usage(".").free>3*1024**3,"Low disk space")
    manifest = (DATA/"manifest.json").read_bytes()
    require(hashlib.sha256(manifest).hexdigest()==MANIFEST,"Changed release")
    meta = json.loads(manifest)
    for name,value in meta["sha256"].items():
        require(hashlib.sha256((DATA/name).read_bytes()).hexdigest()==value,"Changed "+name)
    return meta


def run():
    meta = guard()
    settings = matrix.load_device_config(matrix.CFG).raw
    require(settings["budget"]["cm_pairs"]==1600 and meta["target_pairs"]==1050,"Unexpected profile")
    settings["budget"]["cm_pairs"] = meta["target_pairs"]
    settings["inference"].update(engine="vllm",vllm=dict(enabled=True,
        python="/root/autodl-tmp/envs/vllm/bin/python",gpu_memory_utilization=0.82,max_model_len=8192))
    if not CONF.exists():
        CONF.parent.mkdir(exist_ok=True)
        with CONF.open("x",encoding="utf8") as out:
            yaml.safe_dump(settings,out,sort_keys=False)
    cfg = matrix.load_device_config(str(CONF))
    require(settings==cfg.raw,"Changed protocol")
    tok = cfg.model_path("cmd_dpo.backbone")
    require((Path(tok)/"config.json").exists(),"Missing model")
    if not (LOG/"check.rc").exists():
        result = subprocess.run([sys.executable,"cmd-dpo/scripts/audit_data.py","--data",str(DATA),
            "--tokenizer",tok,"--max-len","4096","--output",str(LOG/"check.json")],env=matrix.stage.ENV)
        (LOG/"check.rc").write_text(str(result.returncode))
    require((LOG/"check.rc").read_text().strip()=="0","Server audit did not finish")
    audit = json.loads((LOG/"check.json").read_text())
    require(audit["ok"] and audit["sha256"]==meta["sha256"] and audit["pairs"]==audit["sft"]==1050 and
            audit["by_domain"]==meta["by_domain"] and audit["eval"]==320 and audit["train_eval_overlap"]==0
            and not any(audit["stated_total_mismatches"].values()),"Audit failed")
    travel=audit["travel_verifier_sensitivity"]
    require(travel["chosen_robustness_pass"]==588 and not travel["rejected_robustness_pass"],"Travel labels")
    matrix.preflight(cfg,"single_gpu")
    import torch
    require(torch.cuda.is_available() and torch.cuda.is_bf16_supported() and
            "5090" in torch.cuda.get_device_name(),"GPU mismatch")
    plan=[]
    for probe,seeds in ((True,[0]),(False,[0,1,2])):
        jobs=matrix.build(cfg,["cmdpo"],seeds,tok,DATA,probe=probe)
        require(len(jobs)==(2 if probe else 27),"Unexpected number of stages")
        for tag,seed,name,cmd in jobs:
            cmd[cmd.index("--device-config")+1]=CONF.as_posix()
            root=Path(cmd[cmd.index("--run-root")+1])
            require(root==matrix.ROOT/("probe" if probe else "main")/"rtmed"/f"seed{seed}","Unexpected run root")
            plan.append((root.as_posix(),seed,name,cmd))
    bind_run(LOG/"frozen",dict(manifest=MANIFEST,config=settings,plan=json.loads(json.dumps(plan))))
    for root,seed,name,cmd in plan:
        guard()
        root=Path(root)
        phase=root.parts[2]
        bind_run(root/"budget_identity",dict(config=settings,seed=seed,tag="rtmed",
                 files=fingerprint_files(sorted(DATA.glob("*.jsonl")))))
        sub=LOG/phase/f"seed{seed}"
        print(time.strftime("%F %T"),phase,seed,name,flush=True)
        if not matrix.stage.run(name,cmd,f"rtx5090_v1/{phase}/rtmed",sub,False,seed):
            raise SystemExit(1)
        if phase=="probe":
            key="cmdpo_sft" if name=="cmdpo_sft" else "cmdpo_cm_dpo"
            saved=(sub/(name+".log")).read_text(encoding="utf8",errors="replace")
            metrics=[p for p in (cfg.path("log_dir")/key).glob("*/metrics.jsonl") if "["+p.parent.name+"] step " in saved]
            require(len(metrics)==1,"Probe log missing")
            steps=[json.loads(s) for s in metrics[0].read_text().splitlines()]
            require([x["step"] for x in steps]==[1,2] and all(math.isfinite(x["loss"]) and
                    math.isfinite(x["grad_norm"]) and x["grad_norm"]>0 for x in steps),"Probe gradients")
    print("All 27 main stages finished",flush=True)


if __name__=="__main__":
    import fcntl
    LOG.mkdir(exist_ok=True,parents=True)
    LOCK.parent.mkdir(exist_ok=True,parents=True)
    with LOCK.open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        run()
