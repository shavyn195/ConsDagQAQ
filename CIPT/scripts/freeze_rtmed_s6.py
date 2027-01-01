"""Freeze the independently audited S6 pool at the largest exact 56:44 prefix."""
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dual_pool_audit import snapshot, load_overlays
from dual_readout import require, digest, read, records, verify_files

CERT = "74aca37ef0ce4931a5b2034640a7063d8d0256ea460c1bf70336b6c5f5eefee3"
SOURCE = Path("runs/local4060/dual_v1")
DEST = Path("data/processed/rtx5090_v1/rtmed_s6_1050")


def select(rows):
    available = Counter(p["domain"] for p,t in rows)
    unit = min(available["travel"]//14,available["retail"]//11)
    limits = {"travel":unit*14,"retail":unit*11}
    chosen, reserve = [], []
    for p,t in rows:
        d = p["domain"]
        if limits[d]:
            limits[d] -= 1
            chosen.append((p,t))
        else:
            reserve.append(p["id"])
    return chosen, reserve


def main():
    from collect_s6 import audit as a, sw
    root = SOURCE/"s6"
    folder = root/"combined-1798797956741979400"
    for trial in ("first","repeat"):
        require(digest(root/f"review-{trial}.json")==CERT,"Unexpected review")
    evidence = read(root/"review-first.json")
    snapshot(folder)
    verify_files(sw.PARENT)
    require(evidence["snapshot"]==read(folder/"verified.json")["report"]
            and evidence["parent"]==read(sw.PARENT/"verified.json")["report"],"Missing source")
    patches,signatures = load_overlays([SOURCE/name for name in evidence["overlays"]])
    require(signatures==evidence["overlays"],"Changed overlay")
    parent = sw.PARENT/"first/derived"
    rows = []
    for src in (parent,folder/"first"):
        for p,t in zip(records(src/"pairs.jsonl"),records(src/"sft.jsonl"),strict=True):
            if p["id"] in patches:
                p,t = a.edits.edit(p,t,patches.pop(p["id"]))
                require(a.edits.signature(p,t)==evidence["changed"][p["id"]],"Changed edit")
            rows.append((p,t))
    require(not patches,"Unused edits")
    held = list(records(parent/"eval.jsonl"))

    def materialize(out,items):
        for name,content in (("pairs",[p for p,t in items]),("sft",[t for p,t in items]),("eval",held)):
            a.data.write_jsonl(out/(name+".jsonl"),content)
        return {p.name:digest(p) for p in out.glob("*.jsonl")}

    with TemporaryDirectory() as tmp:
        require(materialize(Path(tmp),rows)==evidence["hashes"],"Pool replay mismatch")
    selected,reserve = select(rows)
    require(len(selected)==1050 and len(reserve)==67 and len(held)==320,"Wrong split")
    DEST.parent.mkdir(exist_ok=True,parents=True)
    require(not DEST.exists(),"Already frozen")
    with TemporaryDirectory(dir=DEST.parent) as tmp:
        out = Path(tmp)/"staging"
        hashes = materialize(out,selected)
        manifest = dict(protocol="rtmed_v1",mode="minimal",verifier="paper_order_v10",
                        generation="qwen_dual_s6_reconciled_1050",target_pairs=1050,target_eval=320,
                        target_reached=True,original_target_pairs=1600,original_target_reached=False,
                        by_domain=Counter(p["domain"] for p,t in selected),
                        query_sources=Counter(p.get("query_source","original") for p,t in selected),
                        trace_sources=Counter(t["trace_source"] for p,t in selected),
                        selection="domain prefixes in audited collection order, 14:11, no metric selection",
                        reserve_ids=reserve,review_sha256=CERT,sha256=hashes)
        (out/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf8")
        out.rename(DEST)
    print(digest(DEST/"manifest.json"),hashes,manifest["query_sources"])


if __name__=="__main__":
    main()
