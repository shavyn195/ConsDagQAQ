"""Post-hoc CM format and calendar checks. No training, output rewriting or main score changes."""
import argparse
from collections import Counter
from datetime import date,timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time

TAG="rtmed_s7_1600"
SOURCE=Path("data/processed/rtx5090_v1")/TAG
MANIFEST="566d79967472b5c5c839d2043e6e5b2c52352a7e9f5d2e02cca702c3b2b2faf7"
MAIN=Path("runs/rtx5090_v1/main")/TAG
LOG=Path("logs/rtx5090_v1")/TAG
OUT=LOG.parent/"s7_diagnostic_v1"
MODEL=Path("models/Qwen3-4B-Instruct-2507")
STAGES={"sft":"cmdpo_sft","cm_dpo":"cmdpo_dpo","dpo_plain":"cmdpo_dpo_plain"}
JOBS=["base"]+[f"seed{s}/{a}" for s in range(3) for a in STAGES]
PREFIX="<plan>"
sys.path.insert(0,str(Path("cmd-dpo").resolve()))


def check(ok,message):
    if not ok:
        raise ValueError(message)


def read(p):
    return json.loads(p.read_text(encoding="utf8"))


def digest(p):
    h=sha256()
    with p.open("rb") as f:
        for block in iter(lambda:f.read(1024**2),b""):
            h.update(block)
    return h.hexdigest()


def write(path,obj):
    path.parent.mkdir(exist_ok=True,parents=True)
    check(not path.exists(),"Refusing to overwrite "+str(path))
    tmp=path.with_suffix(".partial")
    tmp.write_bytes((json.dumps(obj,ensure_ascii=False,sort_keys=True)+"\n").encode())
    tmp.replace(path)


def corrected(row):
    if row["domain"]!="travel" or "long weekend" not in row["query"]:
        return row
    p=row["profile"]
    first=date.fromisoformat(p["start_date"])
    check(p["days"]==3 and first+timedelta(days=2)==date.fromisoformat(p["end_date"]),"Unexpected span")
    if any((first+timedelta(days=i)).weekday()>=5 for i in range(3)):
        return row
    check(row["query"].count("long weekend")==1,"Ambiguous span")
    return dict(row,query=row["query"].replace("long weekend","three-day"))


def design():
    manifest=SOURCE/"manifest.json"
    check(digest(manifest)==MANIFEST,"Wrong S7")
    for k,v in read(manifest)["sha256"].items():
        check(digest(SOURCE/k)==v,"Changed source")
    rows=[json.loads(x) for x in (SOURCE/"eval.jsonl").read_text(encoding="utf8").splitlines()]
    check(len(rows)==len({r["id"] for r in rows})==320,"Incomplete source")
    fixed=[corrected(r) for r in rows]
    conflicts=[r for r,c in zip(rows,fixed) if r!=c]
    unchanged=[r for r,c in zip(rows,fixed) if r==c]
    # Same hash rule as the 4060 paired wording diagnostic. No selection on outputs.
    sub=[]
    for d in ("travel","retail"):
        sub.extend(sorted((r for r in unchanged if r["domain"]==d),
                   key=lambda r:sha256(("S7-wording-v1/"+r["id"]).encode()).digest())[:32])
    check(len(conflicts)==28 and len(sub)==64,"Changed sample")
    groups={"calendar_original":conflicts,"calendar_corrected":list(map(corrected,conflicts)),
            "free":sub,"prefill":sub}
    return fixed,groups


def export(root):
    fixed,groups=design()
    root.mkdir(exist_ok=True,parents=True)
    raw="".join(json.dumps(x,ensure_ascii=False,sort_keys=True)+"\n" for x in fixed).encode()
    path=root/"eval_calendar.jsonl"
    if not path.exists():
        with path.open("xb") as f:
            f.write(raw)
    check(raw==path.read_bytes(),"Changed calendar supplement")
    meta=dict(manifest=MANIFEST,corrected_sha256=digest(path),jobs=JOBS,limit=2048,prefix=PREFIX,
              groups={k:[r["id"] for r in rows] for k,rows in groups.items()})
    if not (root/"design.json").exists():
        write(root/"design.json",meta)
    check(read(root/"design.json")==meta,"Changed design")
    return groups


def score(groups,outputs):
    from cmdpo.evaluate import score_outputs
    check(set(groups)==set(outputs),"Missing outputs")
    result={}
    for name,rows in groups.items():
        data=outputs[name]
        check([x["id"] for x in data]==[x["id"] for x in rows],"Changed IDs")
        texts=[x["output"] for x in data]
        if name=="prefill":
            # Only the pre-declared input prefix is joined. Never add a closing tag.
            texts=[PREFIX+t for t in texts]
        metrics=score_outputs(rows,texts)
        metrics.pop("rows")
        metrics["starts_tool"]=sum(t.startswith(("<tool_call>","</tool_call>")) for t in texts)
        metrics["length_stops"]=sum(x["finish"]=="length" for x in data)
        result[name]=metrics
    return result


def adapter(job):
    if job=="base":
        return None,{}
    seed,arm=job.split("/")
    root=MAIN/seed
    marker=read(root/(STAGES[arm]+".done"))
    check(marker["inputs"][str((SOURCE/"manifest.json").resolve())]==MANIFEST,"Wrong training data")
    folder=root/arm/"adapter"
    hashes={}
    for name in ("adapter_model.safetensors","adapter_config.json"):
        p=folder/name
        hashes[name]=digest(p)
        check(hashes[name]==marker["outputs"][str(p.resolve())],"Wrong adapter")
    return folder,hashes


def paused():
    return any(p.exists() for p in (OUT/"STOP",LOG/"STOP",SOURCE/"PAUSE",
                                      LOG.parent/"launch/STOP_AFTER_PHASE",LOG.parent/"launch/dual.cancel"))


def primary_ready():
    if not (LOG/"run.rc").exists() or not (LOG/"run.rc").read_text().strip():
        return False
    check((LOG/"run.rc").read_text().strip()=="0","Primary experiment failed")
    plan=read(LOG/"frozen/experiment.identity.json")
    check(plan["manifest"]==MANIFEST and len(plan["plan"])==29,"Wrong frozen plan")
    stages=[(root,name) for root,s,name,cmd in plan["plan"] if root==str(MAIN/f"seed{s}")]
    check(len(stages)==27 and len(set(stages))==27 and
          all((Path(root)/(name+".done")).is_file() for root,name in stages),"Missing primary stage")
    return True


def run(groups):
    import fcntl
    deadline=time.monotonic()+16*3600
    with (OUT/"worker.lock").open("a") as lock,(MAIN.parent.parent/"gpu.lock").open("a") as gpu:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            check(not paused() and time.monotonic()<deadline,"Paused or timeout")
            if primary_ready():
                break
            time.sleep(20)
        fcntl.flock(gpu,fcntl.LOCK_EX|fcntl.LOCK_NB)
        check(not paused() and primary_ready(),"Primary status changed")
        infer(groups)


def infer(groups):
    os.environ["VLLM_WORKER_MULTIPROC_METHOD"]="spawn"
    from vllm import LLM,SamplingParams
    from vllm.lora.request import LoRARequest
    llm=LLM(model=str(MODEL.resolve()),enable_lora=True,max_lora_rank=16,max_loras=1,
            max_cpu_loras=1,gpu_memory_utilization=0.82,max_model_len=8192)
    tok=llm.get_tokenizer()
    prefix=tok.encode(PREFIX,add_special_tokens=False)
    check(prefix==[27,10393,29],"Different plan tokenizer")
    jobs=[]
    for group,rows in groups.items():
        for row in rows:
            prompt=tok.apply_chat_template([{"role":"system","content":row["system_prompt"]},
                                            {"role":"user","content":row["query"]}],
                                          tokenize=False,add_generation_prompt=True,enable_thinking=False)
            ids=tok.encode(prompt,add_special_tokens=False)
            check(len(ids)+2048<=8192,"Would truncate")
            tail=prefix if group=="prefill" else []
            jobs.append((group,row["id"],{"prompt_token_ids":ids+tail},2048-len(tail)))
    for i,job in enumerate(JOBS):
        check(not paused(),"Paused")
        path=OUT/(job+".json")
        folder,hashes=adapter(job)
        ident=dict(job=job,adapter=hashes,design=digest(OUT/"design.json"),code=digest(Path(__file__)))
        if path.exists():
            obj=read(path)
            check(obj["identity"]==ident and score(groups,obj["outputs"])==obj["metrics"],"Changed job")
            continue
        req=LoRARequest(job.replace("/","_"),i+1,str(folder.resolve())) if folder else None
        params=[SamplingParams(temperature=0.0,max_tokens=x[3]) for x in jobs]
        results=llm.generate([x[2] for x in jobs],params,lora_request=req)
        outputs={k:[] for k in groups}
        for (key,rid,prompt,limit),result in zip(jobs,results,strict=True):
            response=result.outputs[0]
            check(result.prompt_token_ids==prompt["prompt_token_ids"] and len(response.token_ids)<=limit,
                  "Unexpected prompt or length")
            outputs[key].append(dict(id=rid,output=response.text,finish=response.finish_reason,
                                     tokens=len(response.token_ids)))
        metrics=score(groups,outputs)
        write(path,dict(identity=ident,metrics=metrics,outputs=outputs))
        print(time.strftime("%F %T"),job,{k:(v["pr"],v["dr"]) for k,v in metrics.items()},flush=True)
    print("All diagnostic jobs finished",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export",type=Path)
    parser.add_argument("--after-primary",action="store_true")
    args=parser.parse_args()
    check(bool(args.export)!=bool(args.after_primary),"Choose export or queue")
    groups=export(args.export or OUT)
    print({k:len(v) for k,v in groups.items()},flush=True)
    if args.after_primary:
        run(groups)
