"""Bind manually reviewed queries or freeze a full S7 release after independent replay."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import collect_s7 as s
import collect_s7_dual as dual
from collect_s7 import check, digest, records, read, gen, a
from dual_pool_audit import load_overlays

DEST=Path("data/processed/rtx5090_v1/rtmed_s7_1600")


def verified(folder):
    cert=read(folder/"verified.json")
    check(cert["review_only"] is True,"Not a review")
    for trial in ("first","repeat"):
        src=folder/trial
        check(digest(src/"report.json")==cert["report"],"Changed review")
        info=read(src/"report.json")
        check(set(info["sha256"])=={"pairs.jsonl","sft.jsonl","ledger.jsonl","inbox.jsonl"},"Missing file")
        check(all(digest(src/k)==h for k,h in info["sha256"].items()),"Changed data")
    module=dual if info["snapshot"].startswith("dual-") else s
    check(info["reviewer"]==digest(Path(module.__file__)),"Wrong collector")
    path=folder.parent/info["snapshot"]
    check(digest(path)==info["boundary"],"Changed collection boundary")
    return info,path


def bind(folder,source,target):
    verified(folder)
    rows=list(records(folder/"first/inbox.jsonl"))
    inbox={r["pair_id"]:r for r in rows}
    check(len(rows)==len(inbox),"Ambiguous request")
    edits=[]
    for line in source.read_text(encoding="utf8").splitlines():
        pid,q=line.split(" ",1)
        check(pid in inbox and q.strip() and q!=inbox[pid]["query"],"Unknown, repeated or unchanged request")
        item=inbox.pop(pid)
        edits.append(dict(pair_id=pid,candidate_sha256=item["candidate_sha256"],
                          basis="calendar_alignment" if item["domain"]=="travel" else "profile_reconstruction",
                          edited_query=q))
    check(edits,"Empty sheet")
    with target.open("x",encoding="utf8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(edits[0]),delimiter="\t")
        writer.writeheader()
        writer.writerows(edits)
    print("Review sheet requires offline replay",len(edits),digest(target))


def take_prefix(previous,extra):
    targets=gen.rt.QUOTAS
    counts=Counter(p["domain"] for p,t in previous)
    check({d:targets[d]-counts[d] for d in targets}==gen.GAPS,"Wrong base pool")
    result=list(previous)
    for p,t in extra:
        d=p["domain"]
        check(d in targets,"Unknown domain")
        if counts[d]<targets[d]:
            result.append((p,t))
            counts[d]+=1
    check(counts==targets and len(result)==1600,"Insufficient strict pairs")
    check(len({p["id"] for p,t in result})==1600,"Repeated pair")
    return result


def check_travel_boundary(mark):
    """Workers may finish a request after the reviewed prefix. Never include that tail silently."""
    root=dual.travel.ROOT
    state=mark["travel_local"]
    check(not (root/"generator.lock").exists() and (root/"complete.json").is_file(),
          "Wait for local travel generation to finish")
    end=read(root/"complete.json")
    check(end==read(root/"progress.json"),"Incomplete local travel final state")
    expected=s.files_for(end["counts"],{"travel":dual.travel.LIMIT})
    check(set(expected)==set(end["files"]) and
          all(end["files"].get(k)==v for k,v in state["files"].items()),"Changed reviewed travel prefix")
    check(all(digest(root/k)==end["files"][k] for k in expected),"Local travel file changed")


def release(folder,sheets):
    from transformers import AutoTokenizer
    from common.device_config import load_device_config
    info,path=verified(folder)
    check(not any(info["remaining"].values()),"Missing strict examples")
    check(not DEST.exists(),"Release exists")
    patches,hashes=load_overlays(sheets)
    check(hashes==info["edits"],"Wrong signed sheets")
    a.data.set_chat_kwargs(load_device_config("rtx5090"))
    tok=AutoTokenizer.from_pretrained(a.rev.stream.TOK,local_files_only=True)
    earlier,held=s.previous()
    other=list(records(a.OTHER_EVAL))
    check(len(other)==320 and held==list(a.rev.eval_rows(a.START)),"Holdouts")
    blocked=set().union(*(a.rev.signatures(p) for p in [p for p,t in earlier]+held+other))
    mark=read(path)
    check("travel_local" in mark and path.name.startswith("dual-"),"Missing local travel review")
    check_travel_boundary(mark)
    with TemporaryDirectory() as tmp:
        out=Path(tmp)/"checked"
        trial=dual.trial(mark,tok,patches,blocked,out)
        check(all(info[k]==v for k,v in trial.items()),"Final replay mismatch")
        extra=list(zip(records(out/"pairs.jsonl"),records(out/"sft.jsonl"),strict=True))
        selected=take_prefix(earlier,extra)
    DEST.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=DEST.parent) as tmp:
        out=Path(tmp)/"verified"
        for name,rows in (("pairs",[p for p,t in selected]),("sft",[t for p,t in selected]),("eval",held)):
            a.data.write_jsonl(out/(name+".jsonl"),rows)
        held_keys=set().union(*(a.rev.signatures(p) for p in held+other))
        result=a.rev.validate_export(out,held_keys,tok)
        travel=result["travel_verifier_sensitivity"]
        check(result["ok"] and result["by_domain"]==gen.rt.QUOTAS and result["train_eval_overlap"]==0
              and result["sft"]==1600 and result["eval"]==320 and not any(result["stated_total_mismatches"].values())
              and travel["chosen_robustness_pass"]==896 and travel["rejected_robustness_pass"]==0,
              "Final audit failed")
        manifest=dict(protocol="rtmed_v1",mode="minimal",generation="dual_qwen_s7_reconciled_1600",
                      target_reached=True,target_pairs=1600,target_eval=320,verifier="paper_order_v10",
                      by_domain=result["by_domain"],sha256=result["sha256"],s6_review=gen.S6_REPORT,
                      s7_report=digest(folder/"first/report.json"),source_snapshot=info["boundary"],
                      selection="S6 pool plus strict S7 domain prefixes, server then local",
                      local_travel_candidates=len(mark["travel_local"]["files"]),
                      local_travel_selected=sum(p["domain"]=="travel" and
                              dual.travel.START<=p["seed"]<dual.travel.START+dual.travel.LIMIT for p,t in selected),
                      query_sources=Counter(p.get("query_source","original") for p,t in selected),
                      trace_sources=Counter(t["trace_source"] for p,t in selected))
        a.rev.save(out/"manifest.json",manifest)
        out.rename(DEST)
    print("Frozen",DEST,digest(DEST/"manifest.json"))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("folder",type=Path)
    action=parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--bind",nargs=2,type=Path,metavar=("REVIEWED_TXT","NEW_TSV"))
    action.add_argument("--freeze",action="store_true")
    action.add_argument("--stop-local-travel",action="store_true")
    parser.add_argument("--sheet",action="append",default=[],type=Path)
    args=parser.parse_args()
    if args.bind:
        bind(args.folder,*args.bind)
    elif args.stop_local_travel:
        info,path=verified(args.folder)
        mark=read(path)
        check("travel_local" in mark and not info["remaining"]["travel"],"Travel still incomplete")
        check(info["edits"]==load_overlays(args.sheet)[1],"Wrong signed sheets")
        check(mark["travel_identity"]==dual.travel.identity(),"Unexpected travel generator")
        state=read(dual.travel.ROOT/"progress.json")
        check(all(state["files"].get(k)==v==digest(dual.travel.ROOT/k)
                  for k,v in mark["travel_local"]["files"].items()),"Changed local travel prefix")
        with (dual.travel.ROOT/"travel.filled").open("x",encoding="ascii") as f:
            print(digest(args.folder/"first/report.json"),file=f)
    else:
        release(args.folder,args.sheet)
