"""Read-only CIPT mirror. Pin training data, join resumed logs, replay compiler retention."""
import argparse
from getpass import getpass
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"cipt"), str(ROOT/"cmd-dpo")]
import rtmed_link as link
from common.provenance import file_sha256

DATA = "data/processed/rtx5090_v1/cipt/pairs.jsonl"
SHA = "57017ed148a2522858c2805a3ddeef25885c80f93b290fb146361b276bbce55b"
RUN = "runs/rtx5090_v1/main/cipt"
LOG = "logs/rtx5090_v1"
ARMS = ("cipt", "cipt_noflip", "cipt_nopair", "cipt_nosft", "cipt_dpo",
        "cipt_random_dpo", "cipt_cm_dpo", "cipt_self_cc_opd")
TRAIN = {"cipt_compiler":"compiler", "cipt_sft":"planner_sft",
         "cipt_train":"cipt", **{a:a for a in ARMS[1:]}}
EVAL = {"cipt_eval":"cipt", **{"eval_"+a:a for a in ARMS[1:]}}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(path):
    with path.open("rb") as f:
        return file_sha256(f).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def stage_files(root, stage):
    if stage in TRAIN:
        return {f"{root}/{TRAIN[stage]}/{f}" for f in (
            "trainer_state.pt","adapter/adapter_config.json","adapter/adapter_model.safetensors")}
    arms = [EVAL[stage]]
    files = set()
    if stage == "cipt_eval":
        arms.append("planner_sft")
        files.update(f"{root}/eval/symbolic_{v}.json" for v in ("gold","predicted"))
    files.update(f"{root}/eval/{a}_{v}{suffix}.json" for a in arms
                 for v in ("gold","predicted") for suffix in ("","_generated"))
    return files


def log_summary(segments, complete):
    steps = {}
    goal = None
    for config, rows in segments:
        check(goal in (None, config["steps"]), "Step budget changed")
        goal = config["steps"]
        if not rows:
            continue
        start = rows[0]["step"]
        check(0 < start <= len(steps)+1, "Gap in training logs")
        # An interrupted segment can extend beyond the last durable checkpoint.
        steps = {i:r for i,r in steps.items() if i < start}
        for r in rows:
            check(r["step"] == len(steps)+1 <= goal, "Nonconsecutive steps")
            check(all(math.isfinite(r[k]) for k in ("loss","time","grad_norm")), "Nonfinite training")
            steps[r["step"]] = r
    if complete:
        check(goal and len(steps)==goal and any(r["grad_norm"]>0 for r in steps.values()),
              "Incomplete or zero-gradient training")
    return dict(step=len(steps), goal=goal, last=steps.get(len(steps)))


def verify_annotations(records, preds):
    """Decode the stored raw text again, including invalid and empty predictions."""
    from ciptlib.quality import verify_annotations as verify
    return verify(records, preds)


def partial_coverage(records, preds):
    """Use the fixed split boundary even when only a prefix has been compiled."""
    from ciptlib.compiler import compiler_metrics, retained_pairs
    count = len(preds)
    check(count <= len(records) and set(preds)=={r["id"] for r in records[:count]},
          "Not a contiguous prefix of the frozen split")
    held = records[:min(300,count)]
    train = [dict(r,pred=preds[r["id"]]) for r in records[300:count]]
    kept, stats = retained_pairs(train,preds) if train else ([],None)
    return dict(compiled=count, held_so_far=len(held),
                partial_metrics=compiler_metrics(held,preds) if held else None,
                train_so_far=len(train), kept_so_far=len(kept),
                partial_retention=stats)


def replay_shards(root, names, fetch, records):
    """Only use full shards from the matching compiler and training file."""
    prefix = root+"/compiler/adapter/"
    cache = [dict(name="pairs.jsonl",sha256=SHA)]
    for rel in sorted(n for n in names if n.startswith(prefix)):
        cache.append(dict(name=Path(rel).name,sha256=digest(fetch(rel))))
    key = hashlib.sha256(json.dumps(cache,sort_keys=True).encode()).hexdigest()
    shards = root+"/compiler_shards/"+key+"/"
    preds = {}
    for i in range(0,len(records),128):
        rel = shards+f"{i:08d}.json"
        if rel not in names:
            break
        part = read(fetch(rel))
        verify_annotations(records[i:i+128],part)
        preds.update(part)
    check(len([f for f in names if f.startswith(shards) and f.endswith(".json")])
          == math.ceil(len(preds)/128),"Missing prediction shard")
    return partial_coverage(records,preds)


def replay_compiler(folder, records):
    from ciptlib.compiler import compiler_metrics, retained_pairs
    preds = read(folder/"preds.json")
    check(len(records)==1500 and len(preds)==1500 and set(preds)=={r["id"] for r in records},
          "Wrong prediction IDs")
    checked = verify_annotations(records,preds)
    for row in records:
        row["pred"] = preds[row["id"]]
    metrics = compiler_metrics(records[:300],preds)
    kept, stats = retained_pairs(records[300:],preds)
    check(metrics == read(folder/"compiler_metrics.json") and stats == read(folder/"retention.json"),
          "Compiler or retention replay changed")
    ident = read(folder/"planner_sft/experiment.identity.json")
    cache = read(folder/"preds.identity.json")
    gate = read(folder/"quality/planner/experiment.identity.json")["inputs"]
    check(gate==dict(compiler=cache,annotations=checked,retained_ids=[r["id"] for r in kept],
                     retention=stats,metrics=metrics),"Planner gate mismatch")
    check(ident["constraints"]=="predicted" and ident["compiler"]==cache and
          ident["retained_ids"]==[r["id"] for r in kept], "Wrong planner inputs")
    for f in (Path(DATA), folder/"compiler/adapter/adapter_config.json",
              folder/"compiler/adapter/adapter_model.safetensors"):
        check([x["sha256"] for x in cache if x["name"]==f.name]==[digest(f)], "Stale compiler cache")
    return dict(metrics=metrics,retention=stats,kept=len(kept))


def collect(client,sftp,seed,dest):
    root = f"{RUN}/seed{seed}"
    def cmd(command):
        return link.command(client, f"cd {link.BASE} && "+command)
    check(digest(Path(DATA))==SHA==cmd("sha256sum "+DATA).decode().split()[0], "Changed dataset")
    names = set(cmd(f"find {root} -type f; find {LOG} -path '*/cipt/seed{seed}/*.log' -type f").decode().splitlines())
    snapshot = dest/"snapshots"/f"seed{seed}-{time.time_ns()}"
    snapshot.mkdir(parents=True)
    files = {}
    def fetch(rel, expected=None, live=False):
        check(re.fullmatch(r"[a-zA-Z0-9_./-]+",rel) and ".." not in rel and
              rel.startswith((root+"/","logs/")), "Invalid path")
        path = (snapshot if live else dest)/rel
        if rel in files and not live:
            check(expected in (None,files[rel]),"Conflicting output hashes")
            return path
        path.parent.mkdir(parents=True, exist_ok=True)
        src = link.BASE+"/"+rel
        size = sftp.stat(src).st_size
        if not expected:
            expected = cmd(f"head -c {size} {rel} | sha256sum").decode().split()[0]
        if not path.exists():
            with NamedTemporaryFile(dir=path.parent, delete=False) as f:
                temp = Path(f.name)
            try:
                if live:
                    temp.write_bytes(cmd(f"head -c {size} {rel}"))
                else:
                    sftp.get(src,str(temp))
                check(temp.stat().st_size==size and digest(temp)==expected,"Transfer mismatch: "+rel)
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
        check(digest(path)==expected,"Changed artifact: "+rel)
        files[rel]=expected
        return path
    identity = read(fetch(root+"/experiment.identity.json"))
    check(identity["protocol"]=="compiled_sft_v12" and identity["seed"]==seed and
          identity["data"]==[dict(name="pairs.jsonl",sha256=SHA)], "Wrong seed or data")
    budget = read(fetch(root+"/budget_identity/experiment.identity.json"))
    check(budget["config"]==identity["config"] and budget["tag"]=="cipt" and
          budget["seed"]==seed and budget["files"]==identity["data"],"Budget identity mismatch")
    logs = {}
    for name in sorted(names):
        m = re.fullmatch(LOG+rf"/\d{{8}}-\d{{6}}/cipt/seed{seed}/([a-z0-9_]+)\.log",name)
        if not m or m[1] not in TRAIN|EVAL:
            continue
        if f"--run-root {root} " not in cmd("head -1 "+name).decode():
            continue
        text = fetch(name,live=True).read_text(encoding="utf8",errors="replace")
        logs.setdefault(m[1],[]).extend(dict.fromkeys(re.findall(r"\[(\d{8}-\d{6})\] step \d+",text)))
    stages, results = [], {}
    for stage in [*TRAIN,*EVAL]:
        marker = f"{root}/{stage}.done"
        done = marker in names
        if done:
            meta = read(fetch(marker))
            check(meta["inputs"][link.BASE+"/"+DATA]==SHA and meta["outputs"],"Wrong stage inputs")
            check(stage in logs,"Missing stage log")
            check(set(meta["outputs"])=={link.BASE+"/"+p for p in stage_files(root,stage)},
                  "Unexpected output set")
            for key, sha in meta["inputs"].items():
                if "/adapter/" in key:
                    check(files.get(key.removeprefix(link.BASE+"/"))==sha, "Wrong upstream adapter")
            for remote, sha in meta["outputs"].items():
                rel = remote[len(link.BASE)+1:]
                if not rel.endswith("/trainer_state.pt"):
                    fetch(rel,sha)
            stages.append(stage)
        if stage not in TRAIN or stage not in logs:
            continue
        label = stage if stage in ("cipt_sft","cipt_compiler") else "cipt_"+TRAIN[stage]
        segments = []
        for stamp in logs[stage]:
            folder = f"logs/{label}/{stamp}"
            config = read(fetch(folder+"/config.json"))
            check(config["seed"]==seed and config["device"]=="rtx5090","Wrong log identity")
            if stage=="cipt_compiler":
                check(config["steps"]==1125,"Wrong compiler budget")
            else:
                check(config["constraints"]=="predicted","Gold training context")
            data = fetch(folder+"/metrics.jsonl",live=True).read_bytes()
            segments.append((config,[json.loads(line) for line in data.splitlines()]))
        results[stage] = log_summary(segments,done)
    replay = None
    if root+"/planner_sft/experiment.identity.json" in names:
        from ciptlib.quality import signature
        for section in ("source","planner"):
            base = root+"/quality/"+section
            gate = read(fetch(base+"/experiment.identity.json"))
            report = read(fetch(base+"/report.json"))
            check(gate["report_sha256"]==signature(report),"Changed CIPT audit")
            if section=="source":
                check(report["sha256"]==SHA and report["n"]==1500,"Different CIPT source")
        for key in ("preds.json","preds.identity.json","retention.json","compiler_metrics.json"):
            fetch(root+"/"+key)
        for arm in ("planner_sft",*ARMS):
            path = f"{root}/{arm}/experiment.identity.json"
            if path in names:
                fetch(path)
        replay = replay_compiler(dest/root,[json.loads(line) for line in Path(DATA).read_bytes().splitlines()])
    elif "cipt_compiler" in stages:
        replay = replay_shards(root,names,fetch,[json.loads(line) for line in Path(DATA).read_bytes().splitlines()])
    report = dict(seed=seed,sha256=SHA,files=files,done=stages,training=results,compiler=replay)
    with (snapshot/"verified.json").open("x",encoding="utf8") as f:
        json.dump(report,f,indent=2,sort_keys=True)
    print(snapshot,len(files),"files",len(stages),"/ 18",replay)
    for name,summary in results.items():
        if name not in stages:
            print(name,summary)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    for key in ("host","instance","known-hosts"):
        p.add_argument("--"+key,required=True)
    p.add_argument("--port",type=int,required=True)
    p.add_argument("--seed",type=int,choices=(0,1,2),required=True)
    args=p.parse_args()
    with link.connection(args,getpass("SSH password: ")) as (client,sftp):
        collect(client,sftp,args.seed,link.INBOX/"cipt_5090")
