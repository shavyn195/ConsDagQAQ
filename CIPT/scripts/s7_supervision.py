"""Read-only replay of the S7 token labels, trace facts and evaluation wrappers."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(HERE),str(HERE/"cmd-dpo/scripts")]
from rtmed_s7_quality import ROOT, MANIFEST, digest, read, records, require
from cmdpo import data
import review4060 as review


def check_batch(tok,batch,index,target,expected_prompt):
    ids=batch["input_ids"][index].tolist()
    labels=batch["labels"][index].tolist()
    mask=batch["response_mask"][index].tolist()
    attn=batch["attention_mask"][index].tolist()
    start=len(expected_prompt)
    end=sum(attn)
    require(start<end and attn==[1]*end+[0]*(len(ids)-end),"Attention mask")
    require(mask==[0]*start+[1]*(end-start)+[0]*(len(ids)-end),"Response boundary")
    require(ids[:start]==expected_prompt and ids[end:]==[tok.pad_token_id]*(len(ids)-end),"Input changed")
    require(labels==[-100]*start+ids[start:end]+[-100]*(len(ids)-end),"Supervised token mismatch")
    require(labels[end-1]==tok.eos_token_id and tok.eos_token_id not in labels[:end-1],"Wrong EOS")
    response=tok.decode(labels[start:end-1],skip_special_tokens=False,clean_up_tokenization_spaces=False)
    require(response==target,"Encoded target changed")
    require("tool_call" not in response and response.count("<plan>")==response.count("</plan>")==1,
            "Wrong wrapper in training")
    return end


def audit(model):
    from transformers import AutoTokenizer
    require(digest(ROOT/"manifest.json")==MANIFEST,"Wrong S7 manifest")
    for name,h in read(ROOT/"manifest.json")["sha256"].items():
        require(digest(ROOT/name)==h,"Input changed")
    tok=AutoTokenizer.from_pretrained(model,local_files_only=True)
    old=data.CHAT_KWARGS
    data.CHAT_KWARGS={"enable_thinking":False}
    try:
        return full_audit(tok)
    finally:
        data.CHAT_KWARGS=old


def full_audit(tok, root=ROOT, manifest=MANIFEST):
    require(digest(root/"manifest.json")==manifest,"Dataset identity mismatch")
    sft=list(records(root/"sft.jsonl"))
    pairs=list(records(root/"pairs.jsonl"))
    key=lambda x:(x["domain"],x["seed"])
    index={key(t):t for t in sft}
    require(len(index)==len(sft)==len(pairs)==len(set(map(key,pairs)))==1600,"Duplicate or missing samples")
    counts=Counter()
    risks=Counter()
    lengths=Counter()
    for i in range(0,len(pairs),4):
        group=pairs[i:i+4]
        targets=[index[key(p)] for p in group]
        train=data.collate([data.encode_example(tok,t["system_prompt"],t["query"],t["target_with_trace"],4096)
                            for t in targets],tok.pad_token_id)
        c,r,meta,dropped=data.collate_pairs(group,tok,4096,delta_field="delta_v_norm")
        require(not dropped and meta["hard_ok"].all().item() and (meta["delta_v"]>0).all().item(),"Pair metadata")
        for j,(p,t) in enumerate(zip(group,targets)):
            d=p["domain"]
            world=review.world(*key(p))
            require(all(t[k]==p[k]==world[k] for k in ("system_prompt","prefs","profile"))
                    and t["query"]==p["query"],"Wrong world")
            plans=[review.parse(p[k]["text"],d) for k in ("chosen","rejected")]
            issues=review.verify_pair(p,world,plans)
            risks.update(issues)
            require(plans[0].render()==t["target"] and t["target_with_trace"]==review.summary_trace(plans[0],world),
                    "Incorrect SFT trace")
            prompt=tok.apply_chat_template([{"role":"system","content":t["system_prompt"]},
                                           {"role":"user","content":t["query"]}],
                                          tokenize=False,add_generation_prompt=True,enable_thinking=False)
            require("tool_call" not in prompt,"Tool markup in prompt")
            prompt_ids=tok.encode(prompt,add_special_tokens=False)
            for label,batch,y in (("sft",train,t["target_with_trace"]),("chosen",c,t["target"]),
                                  ("rejected",r,p["rejected"]["text"])):
                size=check_batch(tok,batch,j,y,prompt_ids)
                lengths[label]=max(lengths[label],size)
                counts[d+"/"+label]+=1
    return dict(manifest=manifest,checked=counts,maximum_tokens=lengths,pair_review_flags=risks)


def wrappers(rows):
    result={}
    for domain in ("travel","retail"):
        group=[r["response"] for r in rows if r["domain"]==domain]
        if group:
            result[domain]=dict(n=len(group),starts_tool=sum(x.startswith(("<tool_call>","</tool_call>")) for x in group),
              starts_think=sum(x.startswith("<think>") for x in group),
              starts_plan=sum(x.startswith("<plan>") for x in group),
              tool_without_plan=sum("tool_call>" in x and "<plan>" not in x and "</plan>" not in x for x in group))
    return result


def evaluation(snapshot):
    snap=read(snapshot)
    require(snap["manifest"]==MANIFEST,"Wrong snapshot")
    result={}
    for k in snap["evaluations"]:
        sha=snap["files"][k]
        require(len(sha)==64 and all(c in "0123456789abcdef" for c in sha),"Invalid hash")
        path=snapshot.parent/"objects"/sha
        require(digest(path)==sha,"Changed result")
        result[k]=wrappers(read(path)["rows"])
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tokenizer",type=Path)
    parser.add_argument("--snapshot",type=Path)
    args=parser.parse_args()
    if not (args.tokenizer or args.snapshot):
        parser.error("Supply --tokenizer or --snapshot")
    report={}
    if args.tokenizer:
        report["training"]=audit(args.tokenizer)
    if args.snapshot:
        report["model_outputs"]=evaluation(args.snapshot)
    print(json.dumps(report,indent=2,sort_keys=True))
    if report.get("training",{}).get("pair_review_flags"):
        raise SystemExit(1)
