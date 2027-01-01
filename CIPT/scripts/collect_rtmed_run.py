"""Mirror completed S6 evidence. Read-only SSH, no optimizer states or probe weights."""
import argparse
from getpass import getpass
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
from tempfile import NamedTemporaryFile
import time

import rtmed_link as link
from train_s6_5090 import DATA, LOG, MANIFEST
from dual_readout import digest, read, records, require

STORE = link.INBOX/"s6"/"training"
RUN = "runs/rtx5090_v1"
JOURNAL = LOG.as_posix()


def safe(name):
    path = PurePosixPath(name)
    require(re.fullmatch(r"[a-zA-Z0-9_./-]+",name) and path.as_posix()==name and not path.is_absolute()
            and ".." not in path.parts and all(re.match("[A-Za-z0-9_]",p) for p in path.parts),"Unexpected path")
    return name


def check_steps(rows,goal,done):
    require((not done or len(rows)==goal) and len(rows)<=goal,"Unexpected step count")
    for i,row in enumerate(rows,1):
        require(row["step"]==i and all(math.isfinite(row[k]) for k in ("loss","grad_norm","time")),
                "Nonfinite or nonsequential metrics")
    if done:
        require(any(r["grad_norm"]>0 for r in rows),"No gradient throughout stage")
    return dict(step=len(rows),goal=goal,last=rows[-1] if rows else None)


def verify_eval(path):
    from cmdpo.evaluate import score_outputs
    raw = read(path)
    held = list(records(DATA/"eval.jsonl"))
    require(len(raw["rows"])==len(held)==320,"Incomplete evaluation")
    replay = score_outputs(held,[r["response"] for r in raw["rows"]])
    require(replay.pop("rows")==raw["rows"] and replay==raw["metrics"],"Evaluation replay changed")
    return replay


def collect(client,sftp):
    require(digest(DATA/"manifest.json")==MANIFEST,"Changed local release")
    hashes = read(DATA/"manifest.json")["sha256"]
    for key,h in hashes.items():
        require(digest(DATA/key)==h,"Changed local data")
    def command(cmd):
        return link.command(client,f"cd {link.BASE} && "+cmd)
    def remote_hash(key):
        return command("sha256sum -- "+safe(key)).decode().split()[0]
    for name,h in {**hashes,"manifest.json":MANIFEST}.items():
        require(remote_hash((DATA/name).as_posix())==h,"Changed server data")
    store = STORE/"objects"
    store.mkdir(parents=True,exist_ok=True)
    entries,steps,evals = {},{},{}
    def fetch(key,expected=None,live=False):
        safe(key)
        origin=link.BASE+"/"+key
        size=sftp.stat(origin).st_size
        expected = expected or (command(f"head -c {size} -- {key} | sha256sum").decode().split()[0]
                                if live else remote_hash(key))
        require(re.fullmatch("[0-9a-f]{64}",expected),"Invalid checksum")
        dest=store/expected
        if not dest.exists():
            with NamedTemporaryFile(dir=store,delete=False) as f:
                temp=Path(f.name)
            try:
                if live:
                    temp.write_bytes(command(f"head -c {size} -- {key}"))
                else:
                    sftp.get(origin,str(temp))
                require(temp.stat().st_size==size and digest(temp)==expected,"Transfer changed: "+key)
                temp.replace(dest)
            finally:
                temp.unlink(missing_ok=True)
        else:
            require(digest(dest)==expected,"Local object changed")
        entries[key]=expected
        return dest

    frozen=read(fetch(JOURNAL+"/frozen/experiment.identity.json"))
    require(frozen["manifest"]==MANIFEST and len(frozen["plan"])==29,"Unexpected plan")
    for name in ("check.json","rtx5090/device.yaml","run2.log"):
        fetch(JOURNAL+"/"+name,live=name.endswith(".log"))
    inventory=command(f"find {RUN}/probe/rtmed {RUN}/main/rtmed {JOURNAL} -type f").decode().splitlines()
    names=set(inventory)
    for key in sorted(names):
        if key.startswith(RUN+"/") and key.endswith("/experiment.identity.json"):
            fetch(key)
    done=[]
    for root,seed,name,cmd in frozen["plan"]:
        probe = root==f"{RUN}/probe/rtmed/seed0"
        require((probe or root==f"{RUN}/main/rtmed/seed{seed}") and seed in (0,1,2)
                and re.fullmatch(r"cmdpo_[a-z0-9_]+",name),"Unexpected stage")
        phase="probe" if probe else "main"
        key=f"{phase}/seed{seed}/{name}"
        logfile=f"{JOURNAL}/{key}.log"
        mark=f"{root}/{name}.done"
        finished=mark in names
        require(not finished or logfile in names,"Missing stage log")
        if logfile not in names:
            continue
        log=fetch(logfile,live=not finished).read_text(encoding="utf8",errors="replace")
        if finished:
            marker=read(fetch(mark))
            require(marker["inputs"].get(f"{link.BASE}/{DATA.as_posix()}/manifest.json")==MANIFEST,"Wrong input")
            require(marker["outputs"],"Missing stage outputs")
            for absolute,h in marker["outputs"].items():
                rel=PurePosixPath(absolute).relative_to(link.BASE).as_posix()
                require(rel.startswith(root+"/"),"Out-of-scope output")
                if rel.endswith("/trainer_state.pt") or (probe and rel.endswith(".safetensors")):
                    continue
                require(rel.endswith(("/adapter_config.json","/adapter_model.safetensors"))
                        or re.search(r"/eval_[a-z0-9_]+\.json$",rel),"Unexpected artifact")
                obj=fetch(rel,h)
                if "/eval_" in rel:
                    evals[rel]=verify_eval(obj)
            done.append(key)
        task=cmd[cmd.index("--stage")+1]
        if task=="eval":
            continue
        label=cmd[cmd.index("--label")+1] if "--label" in cmd else ("sft" if task=="sft" else "cm_dpo")
        stamps=list(dict.fromkeys(re.findall(r"\[(\d{8}-\d{6})\] step \d+",log)))
        require(not finished or stamps,"Missing metrics")
        if stamps:
            folder=f"logs/cmdpo_{label}/{stamps[-1]}"
            config=read(fetch(folder+"/config.json"))
            goal=2 if probe else (99 if task=="sft" else 33)
            require(config["seed"]==seed and config["steps"]==goal and config["eff_batch"]==32,"Changed budget")
            rows=list(records(fetch(folder+"/metrics.jsonl",live=not finished)))
            steps[key]=check_steps(rows,goal,finished)
    summary=dict(manifest=MANIFEST,done=done,training=steps,evaluations=evals,files=entries)
    path=STORE/f"snapshot-{time.time_ns()}.json"
    with path.open("x",encoding="utf8") as out:
        json.dump(summary,out,indent=2,sort_keys=True)
    print(path,len(entries),"verified files",len(done),"completed stages including probes",
          len(evals),"replayed evaluations",flush=True)
    for name,state in steps.items():
        if name not in done:
            print(name,state)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("host","instance","known-hosts"):
        parser.add_argument("--"+name,required=True)
    parser.add_argument("--port",type=int,required=True)
    args=parser.parse_args()
    with link.connection(args,getpass("SSH password: ")) as (client,sftp):
        collect(client,sftp)
