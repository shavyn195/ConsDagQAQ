"""S7 paired wording stress test, local NF4 only. Run from CIPT root."""
import argparse
from collections import Counter
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import re
import shutil
import sys
import time
from filelock import FileLock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common.provenance import bind_run, fingerprint_files
from s7_wording import frozen, MANIFEST, require, digest, read
from cmdpo.data import prompt_ids
from cmdpo.evaluate import score_outputs

S7 = Path("runs/local4060/dual_v1/s7")
OUT = S7/"wording_nf4_v1"
MODEL = Path("models/Qwen3-4B-Instruct-2507")
STAGES = {"sft":"cmdpo_sft", "cm_dpo":"cmdpo_dpo", "dpo_plain":"cmdpo_dpo_plain"}
MAX_NEW = 2048


def write(path, value):
    temp = path.with_suffix(".part")
    temp.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2), encoding="utf8")
    temp.replace(path)


def design(pairs):
    return [dict(id=a["id"], domain=a["domain"], original=a["query"], rewrite=b["query"],
                 system_sha256=hashlib.sha256(a["system_prompt"].encode()).hexdigest()) for a,b in pairs]


def anchor(pairs, root):
    root.mkdir(parents=True, exist_ok=True)
    path = root/"design.json"
    expected = dict(manifest=MANIFEST, pairs=design(pairs), arms=["base", *STAGES], seeds=[0,1,2],
                    max_new=MAX_NEW, batch="original and rewrite together", precision="NF4 BF16 double quant")
    if not path.exists():
        write(path,expected)
    require(read(path)==expected, "Changed wording design")
    return digest(path)


def adapter_files(snapshot, seed, arm):
    snap = read(snapshot)
    require(snap["manifest"]==MANIFEST, "Wrong snapshot")
    stage = f"main/seed{seed}/{STAGES[arm]}"
    if stage not in snap["done"]:
        return None
    goal = 150 if arm=="sft" else 50
    require(snap["training"][stage]["step"]==snap["training"][stage]["goal"]==goal,"Partial checkpoint")
    prefix = f"runs/rtx5090_v1/main/rtmed_s7_1600/seed{seed}/{arm}/adapter/"
    files = {}
    for name in ("adapter_config.json", "adapter_model.safetensors"):
        sha = snap["files"][prefix+name]
        require(re.fullmatch("[0-9a-f]{64}",sha),"Invalid adapter digest")
        obj = snapshot.parent/"objects"/sha
        require(digest(obj)==sha,"Damaged adapter")
        files[name] = obj
    config = read(files["adapter_config.json"])
    require(config["peft_type"]=="LORA" and config["r"]==16 and
            Path(config["base_model_name_or_path"]).name==MODEL.name,"Unexpected LoRA")
    return files


def paired(a,b):
    require(len(a)==len(b)>0 and all((x["id"],x["domain"])==(y["id"],y["domain"])
            for x,y in zip(a,b)), "Unpaired outputs")
    result = {}
    for key in ("all","travel","retail"):
        xs = [(x["feasible"],y["feasible"]) for x,y in zip(a,b) if key=="all" or x["domain"]==key]
        if xs:
            counts = Counter(xs)
            result[key] = dict(n=len(xs), both=counts[True,True], neither=counts[False,False],
                               left_only=counts[True,False], right_only=counts[False,True],
                               delta_right_minus_left=(counts[False,True]-counts[True,False])/len(xs))
    return result


def summarize(pairs,outputs):
    require(len(pairs)==len(outputs) and all(a["id"]==b["id"]==o["id"] for (a,b),o in zip(pairs,outputs)),
            "Wrong output order")
    report, rows = {}, []
    for i,side in enumerate(("original","rewrite")):
        sc = score_outputs([p[i] for p in pairs], [o[side] for o in outputs])
        rows.append(sc.pop("rows"))
        sc["hit_token_cap"] = sum(o["tokens"][i]>=MAX_NEW for o in outputs)
        report[side] = sc
    report["original_vs_rewrite"] = paired(*rows)
    return report,rows


def load(model_path, adapter=None):
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
    from peft import PeftModel
    torch.manual_seed(5090)
    tok = AutoTokenizer.from_pretrained(model_path, local_files_only=True, padding_side="left")
    model = AutoModelForCausalLM.from_pretrained(
        model_path, local_files_only=True, device_map={"":0}, dtype=torch.bfloat16,
        quantization_config=BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,bnb_4bit_use_double_quant=True),
        attn_implementation="sdpa")
    if adapter:
        model = PeftModel.from_pretrained(model, str(adapter), is_trainable=False,
                                         local_files_only=True, autocast_adapter_dtype=False)
        require(any("lora_B" in n for n,p in model.named_parameters()),"LoRA not attached")
    require(model.is_loaded_in_4bit and all(p.device.type=="cuda" for p in model.parameters()),"Expected CUDA NF4")
    return model.eval(), tok


def infer(model,tok,pair,max_new=MAX_NEW):
    import torch
    ids = [prompt_ids(tok,x["system_prompt"],x["query"]) for x in pair]
    enc = tok.pad({"input_ids":ids},padding=True,return_tensors="pt").to("cuda")
    length = enc.input_ids.shape[1]
    require(length+max_new <= model.config.max_position_embeddings,"Would truncate input")
    with torch.inference_mode():
        # Direct kwargs override the Qwen model's sampling defaults. Passing
        # GenerationConfig alone may restore do_sample=True in Transformers 4.x.
        gen=model.generate(**enc, do_sample=False, temperature=None, top_k=None, top_p=None,
                           max_new_tokens=max_new, use_cache=True, num_beams=1,
                           pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
    seqs=gen[:,length:].tolist()
    lengths=[s.index(tok.eos_token_id)+1 if tok.eos_token_id in s else len(s) for s in seqs]
    a,b = tok.batch_decode(seqs,skip_special_tokens=True)
    return dict(id=pair[0]["id"],original=a,rewrite=b,tokens=lengths, prompt_tokens=list(map(len,ids)))


def run_arm(folder,pairs,identity,files):
    import torch
    import subprocess
    bind_run(folder,identity)
    adapter = None
    if files:
        adapter = folder/"adapter"
        adapter.mkdir(exist_ok=True)
        for name,src in files.items():
            dst = adapter/name
            if not dst.exists():
                shutil.copyfile(src,dst)
            require(digest(dst)==src.name,"Adapter mismatch")
    model=tok=None
    outputs=[]
    start=time.time()
    for i,pair in enumerate(pairs):
        path = folder/f"pair-{i:02}.json"
        if not path.exists():
            if (OUT/"STOP").exists():
                raise SystemExit("Paused between pairs")
            while True:
                temp = int(subprocess.check_output(["nvidia-smi","-i","0","--query-gpu=temperature.gpu",
                                                    "--format=csv,noheader,nounits"],text=True,timeout=10).strip())
                if temp<83:
                    break
                time.sleep(15)
            if model is None:
                model,tok = load(MODEL,adapter)
            output=infer(model,tok,pair)
            write(path,output)
            print(folder.name,i+1,output["tokens"],round(time.time()-start,1),
                  "s, peak MiB",round(torch.cuda.max_memory_allocated()/2**20),flush=True)
        outputs.append(read(path))
    report,rows=summarize(pairs,outputs)
    result = dict(summary=report,files=fingerprint_files(sorted(folder.glob("pair-*.json"))))
    if (folder/"result.json").exists():
        require(read(folder/"result.json")==result,"Changed completed outputs")
    else:
        write(folder/"result.json",result)
    return rows


def ready():
    index=MODEL/"model.safetensors.index.json"
    return index.exists() and all((MODEL/name).is_file() for name in set(read(index)["weight_map"].values()))


def run(pairs, design_digest, watch):
    import torch
    import gc
    deadline=time.time()+watch*3600
    ident=None
    results={}
    while True:
        if (OUT/"STOP").exists():
            return
        if ready():
            if ident is None:
                require(all(digest(MODEL/n)==digest(MODEL.with_name(MODEL.name+"-tokenizer")/n)
                            for n in ("tokenizer.json","tokenizer_config.json","config.json")), "Backbone mismatch")
                scripts=Path(__file__).parent
                ident=dict(design=design_digest, model=fingerprint_files(sorted(MODEL.glob("*.safetensors"))+
                       sorted(MODEL.glob("*.json"))),gpu=torch.cuda.get_device_name(),
                       libraries={k:version(k) for k in ("peft","torch","bitsandbytes","transformers")},
                       code=fingerprint_files([Path(__file__),scripts/"s7_wording.py",scripts/"rtmed_s7_quality.py",
                                               *sorted(Path("cmd-dpo/cmdpo").glob("*.py"))]))
                bind_run(OUT,ident)
            jobs=[("base",None,None)]+[(f"seed{s}_{a}",s,a) for s in range(3) for a in STAGES]
            for label,seed,arm in jobs:
                if label in results:
                    continue
                files=None
                if arm:
                    snaps=sorted((S7/"training").glob("snapshot-*.json"))
                    if not snaps:
                        continue
                    try:
                        files=adapter_files(snaps[-1],seed,arm)
                    except json.JSONDecodeError:
                        continue  # snapshot still being written
                    if not files:
                        continue
                identity=dict(**ident,label=label,adapter={k:v.name for k,v in (files or {}).items()})
                print("starting",label,flush=True)
                results[label]=run_arm(OUT/label,pairs,identity,files)
                gc.collect()
                torch.cuda.empty_cache()
                comp={}
                for s in range(3):
                    right=f"seed{s}_cm_dpo"
                    for ref in ("sft","dpo_plain"):
                        left=f"seed{s}_{ref}"
                        if left in results and right in results:
                            comp[left+"_vs_cm_dpo"]={k:paired(results[left][i],results[right][i])
                                                       for i,k in enumerate(("original","rewrite"))}
                write(OUT/"comparisons.json",dict(completed=list(results),paired=comp))
            if len(results)==len(jobs):
                print("complete",flush=True)
                return
        if time.time()>=deadline:
            return
        print("waiting for", "adapters" if ident else "model shards",time.strftime("%H:%M:%S"),flush=True)
        time.sleep(60)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--design-only",action="store_true")
    parser.add_argument("--watch-hours",type=float,default=0)
    args=parser.parse_args()
    OUT.mkdir(exist_ok=True,parents=True)
    with FileLock(str(OUT/"worker.lock"),timeout=0):
        pairs=frozen()
        sha=anchor(pairs,OUT)
        print("design",sha,flush=True)
        if not args.design_only:
            run(pairs,sha,args.watch_hours)
