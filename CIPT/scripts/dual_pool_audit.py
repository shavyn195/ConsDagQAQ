"""Check a cumulative S5/S6 review against joint-04, without creating a trainable release."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from dual_readout import CAPS, QUOTAS, digest, read, records, require, verify_files

PARENT = "21977e3a7ba80b50b073e22a47a4aada30e836483ba17fe71ce32ce2f9a6c4dd"
FILES = {"ledger.jsonl", "pairs.jsonl", "sft.jsonl"}


def snapshot(folder):
    cert, boundary = read(folder/"verified.json"), read(folder/"boundary.json")
    require(cert.get("review_only") is True and boundary["parent"] == PARENT, "Unexpected parent")
    for trial in ("first", "repeat"):
        root = folder/trial
        require(digest(root/"report.json") == cert["report"], "Report changed")
        report = read(root/"report.json")
        require(report.get("review_only") is True and report["boundary"] == digest(folder/"boundary.json"),
                "Boundary changed")
        require(set(report["sha256"]) == FILES and {p.name for p in root.iterdir()} == FILES | {"report.json"},
                "Unexpected outputs")
        for name in FILES:
            require(digest(root/name) == report["sha256"][name], "Changed "+name)
    return report, boundary


def check_lengths(tok, prefix, answers, limit):
    if hasattr(prefix, "keys"):
        prefix = prefix["input_ids"]
    require(isinstance(prefix, list) and prefix and all(isinstance(x, int) for x in prefix), "Bad prompt IDs")
    sizes = [len(prefix)+len(tok.encode(text, add_special_tokens=False))+1 for text in answers]
    require(len(sizes) == 3 and max(sizes) <= limit, "Prompt plus target exceeds budget")
    return sizes


def account(used, actual, sources):
    totals = Counter(used)
    for source in sources.values():
        for d, counts in source["counts"].items():
            require(d in CAPS and all(type(n) is int and n >= 0 for n in counts.values()), "Bad count")
            totals[d] += sum(counts.values())
    require(set(totals) == set(CAPS) and all(totals[d] <= CAPS[d] for d in CAPS), "Ceiling exceeded")
    return {d: dict(used=totals[d], left=CAPS[d]-totals[d], kept=actual[d], target=n,
                    gap=max(0,n-actual[d])) for d,n in QUOTAS.items()}


def load_overlays(sheets):
    patches, evidence = {}, {}
    for path in sheets:
        require(path.name not in evidence, "Repeated review file")
        evidence[path.name] = digest(path)
        with path.open(encoding="utf8",newline="") as f:
            rows = list(csv.DictReader(f,delimiter="\t"))
        require(rows and digest(path) == evidence[path.name], "Empty or changed overlay")
        for row in rows:
            require(row["pair_id"] not in patches, "Duplicate semantic review")
            patches[row["pair_id"]] = row
    return patches, evidence


def inspect(folder, sheets=()):
    from transformers import AutoTokenizer
    import collect_s6 as s6
    from collect_s6 import audit as a, sw
    from common.device_config import load_device_config
    report, bound = snapshot(folder)
    base = sw.PARENT
    verify_files(base)
    require(read(base/"verified.json")["report"] == PARENT, "Different base")
    batch = folder.parent.name
    require(batch in ("s5", "s6"), "Require an S5 or S6 snapshot")
    collector = s6 if batch == "s6" else s6.s5
    require(digest(Path(collector.__file__)) == bound["reviewer"] and
            digest(Path(s6.s4.__file__)) == bound["shared_verifier"], "Changed review implementation")
    sources = {name:state for name,_,state,_,_ in collector.sources()}
    require(sources == bound["sources"], "Source manifest changed")
    for sheet, value in bound["sheets"].items():
        require(Path(sheet).name == sheet and digest(a.ROOT/sheet) == value, "Invalid edit sheet")
    require({"individual-s1a.tsv","individual-s1b.tsv","individual-s12.tsv","individual-s4.tsv",
             "individual-s5.tsv"} <= set(bound["sheets"]), "Incomplete signed reviews")
    src, extra = base/"first", folder/"first"
    baseline = src/"derived"
    held = list(records(baseline/"eval.jsonl"))
    other = list(records(a.OTHER_EVAL))
    require(held == list(a.rev.eval_rows(a.START)) and len(held) == len(other) == 320, "Bad holdout")
    blocked = set().union(*(a.rev.signatures(r) for r in held+other))
    pairs, targets, ids = [], [], set()
    patches, overlays = load_overlays(sheets)
    changed = {}
    counts, edits, traces, failures, lengths = (Counter() for _ in range(5))
    tok = AutoTokenizer.from_pretrained(a.rev.stream.TOK,local_files_only=True)
    a.data.set_chat_kwargs(load_device_config("rtx5090"))
    for root, items in ((src,baseline),(extra,extra)):
        ledger = list(records(root/"ledger.jsonl"))
        rows = [x for x in ledger if x["status"] == "derived"]
        if root == extra:
            require(len(ledger)==report["raw"] and len(rows)==report["kept"], "Incorrect ledger count")
            require(Counter(x["source"]+"/"+x["domain"]+"/"+x["status"] for x in ledger) == report["counts"],
                    "Incorrect source accounting")
        for log,p,t in zip(rows, records(items/"pairs.jsonl"),records(items/"sft.jsonl"), strict=True):
            d = p["domain"]
            require(p["id"] == log["id"] and d == log["domain"] and p["id"] not in ids and
                    a.edits.signature(p,t) == log["derived_sha256"], "Wrong ledger binding")
            ids.add(p["id"])
            if p["id"] in patches:
                patch = patches.pop(p["id"])
                require("query_source" not in p and d in QUOTAS, "Expected unedited source query")
                p,t = a.edits.edit(p,t,patch)
                require(not a.repair.query_flags(p,a.rev.parse(p["chosen"]["text"],d)), "Unresolved wording")
                changed[p["id"]] = a.edits.signature(p,t)
            require(all(p[k] == t[k] for k in ("domain","seed","query","profile","prefs","system_prompt"))
                    and p["chosen"]["text"] == t["target"], "Unpaired example")
            require(p["chosen"]["verdict"]["feasible"] and not p["rejected"]["verdict"]["feasible"],
                    "Reversed preference")
            prefix = a.data.prompt_ids(tok,p["system_prompt"],p["query"])
            sizes = check_lengths(tok,prefix,[p["chosen"]["text"],p["rejected"]["text"],t["target_with_trace"]],
                                  a.rev.LIMIT)
            for key, n in zip(("chosen","rejected","sft"),sizes):
                lengths[d+"/"+key] = max(lengths[d+"/"+key],n)
            counts[d] += 1
            edits[d+"/"+p.get("query_source","original")] += 1
            traces[t["trace_source"]] += 1
            failures[d+"/"+",".join(sorted(k for k,v in p["rejected"]["verdict"]["hard"].items() if not v))] += 1
            pairs.append(p)
            targets.append(t)
    require(not patches, "Unbound semantic review")
    require(counts == report["cumulative"], "Wrong cumulative counts")
    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        for name, rows in (("pairs",pairs),("sft",targets),("eval",held)):
            a.data.write_jsonl(tmp/(name+".jsonl"),rows)
        result = a.rev.validate_export(tmp, blocked, tok)
    sensitivity = result["travel_verifier_sensitivity"]
    require(not any(result["stated_total_mismatches"].values()) and
            sensitivity["chosen_robustness_pass"] == counts["travel"] and
            sensitivity["rejected_robustness_pass"] == 0,"Strict direction or prices failed")
    return dict(review_only=True, snapshot=read(folder/"verified.json")["report"], parent=PARENT,
                verifier=digest(Path(__file__)), hardware=digest(Path("hardware/rtx5090/device.yaml")),
                overlays=overlays, changed=changed,
                domains=account(s6.gen.s1.SPENT,counts,sources), total=len(pairs), holdout=len(held),
                max_tokens=lengths, traces=traces, query_sources=edits, negative_violations=failures,
                travel=sensitivity, stated_total_mismatches=result["stated_total_mismatches"],
                distribution=result["pair_distribution"], hashes=result["sha256"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot",type=Path)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--overlay",action="append",default=[],type=Path,
                        help="Apply source-bound semantic edits in memory after checking the ledger")
    args = parser.parse_args()
    result = inspect(args.snapshot,args.overlay)
    payload = json.dumps(result,indent=2,sort_keys=True)
    if args.output:
        with args.output.open("x",encoding="utf8") as f:
            f.write(payload+"\n")
    print(payload)
