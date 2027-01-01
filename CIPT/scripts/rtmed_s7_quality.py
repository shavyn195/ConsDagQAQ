"""Read-only S7 diagnostics. No resampling, checkpoint selection or model inference."""
import argparse
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from pathlib import Path
import re
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cmd-dpo"))
from dual_readout import digest, read, records, require
from cmdpo.evaluate import score_outputs

ROOT = Path("data/processed/rtx5090_v1/rtmed_s7_1600")
MANIFEST = "566d79967472b5c5c839d2043e6e5b2c52352a7e9f5d2e02cca702c3b2b2faf7"


def weekday_conflict(row):
    if row["domain"] != "travel" or not re.search(r"\bweekend\b", row["query"], re.I):
        return False
    p = row["profile"]
    first, last = date.fromisoformat(p["start_date"]), date.fromisoformat(p["end_date"])
    require((last-first).days+1 == p["days"] > 0, "Bad date range")
    return all((first+timedelta(days=i)).weekday() < 5 for i in range(p["days"]))


def similar_rows(queries):
    # Exact Jaccard over word trigrams. Count rows with a neighbour, not all pair combinations.
    index = defaultdict(list)
    sizes, matched = [], set()
    for i, text in enumerate(queries):
        words = re.findall(r"\w+", text.casefold())
        grams = set(zip(words, words[1:], words[2:]))
        sizes.append(len(grams))
        intersections = Counter()
        for g in grams:
            intersections.update(index[g])
            index[g].append(i)
        for j, shared in intersections.items():
            if 5*shared >= 4*(sizes[j]+len(grams)-shared):
                matched.update((i,j))
    return len(matched)


def describe(rows):
    queries = [r["query"] for r in rows]
    return dict(n=len(rows), unique_queries=len(set(queries)),
                unique_system_prompts=len({r["system_prompt"] for r in rows}),
                median_whitespace_words=median(len(q.split()) for q in queries),
                trigram_jaccard_ge_080=similar_rows(queries))


def compare(rows):
    from audit_data import edit_profile
    from cmdpo import retail, schema
    changes, soft, violations, edit_counts = Counter(), Counter(), Counter(), Counter()
    swaps = 0
    for p in rows:
        c, r = p["chosen"], p["rejected"]
        require(p["hard_ok"] and c["verdict"]["feasible"] and not r["verdict"]["feasible"], "Bad label")
        soft["higher" if c["soft"] > r["soft"] else "lower" if c["soft"] < r["soft"] else "tie"] += 1
        violations["+".join(sorted(k for k,v in r["verdict"]["hard"].items() if not v))] += 1
        parser = retail if p["domain"]=="retail" else schema
        win, lose = (parser.parse_plan(s["text"])[0] for s in (c,r))
        require(win is not None and lose is not None, "Invalid plan")
        edit_counts[edit_profile(win,lose)["items"]] += 1
        n, m = len(win.items), len(lose.items)
        changes["longer" if n>m else "shorter" if n<m else "tie"] += 1
        if p["domain"]=="retail":
            a,b = ({it.db_lookup_key for it in plan.items} for plan in (win,lose))
            swaps += int(len(a)==n==m==len(b) and len(a-b)==len(b-a)==1)
    return dict(soft=soft, violations=violations, item_edit_distance=edit_counts,
                chosen_item_count=changes, longer_wins_half_ties=(changes["longer"]+.5*changes["tie"])/len(rows),
                retail_one_unordered_swap=swaps, edited_queries=sum("query_source" in p for p in rows))


def slices(held, rows):
    require(len(held)==len(rows) and all((h["domain"],h["id"])==(p["domain"],p["id"])
            for h,p in zip(held,rows)), "Wrong evaluation order or IDs")
    masks = {"full":list(range(len(held))), "without_weekday_conflicts":[], "weekday_conflicts":[],
             "travel_without_weekday_conflicts":[], "retail":[]}
    for i,h in enumerate(held):
        if weekday_conflict(h):
            masks["weekday_conflicts"].append(i)
        else:
            masks["without_weekday_conflicts"].append(i)
            masks["retail" if h["domain"]=="retail" else "travel_without_weekday_conflicts"].append(i)
    result = {}
    for key,idx in masks.items():
        if not idx:
            continue
        scores = score_outputs([held[i] for i in idx],[rows[i]["response"] for i in idx])
        del scores["rows"]
        result[key] = scores
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot",type=Path,help="Optional local S7 training mirror snapshot")
    args = parser.parse_args()
    require(digest(ROOT/"manifest.json")==MANIFEST,"Changed manifest")
    for name,h in read(ROOT/"manifest.json")["sha256"].items():
        require(digest(ROOT/name)==h,"Changed data")
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cmd-dpo/scripts"))
    import review4060 as rev
    from audit_data import audit
    audit_result = audit(ROOT)
    require(audit_result["ok"] and not any(audit_result["stated_total_mismatches"].values()),"Audit failed")
    pairs,held = (list(records(ROOT/(k+".jsonl"))) for k in ("pairs","eval"))
    blocked = set().union(*(rev.signatures(h) for h in held))
    observed = set()
    for p in pairs:
        sig = rev.signatures(p)
        require(not (sig & blocked or sig & observed),"Duplicate or holdout overlap")
        observed.update(sig)
    report = dict(manifest=MANIFEST, weekday_conflicts=[h["id"] for h in held if weekday_conflict(h)])
    oracle = score_outputs(held,[rev.world(h["domain"],h["seed"])["gold"].render() for h in held])
    report["oracle"] = oracle["by_domain"]
    for domain in ("travel","retail"):
        data = [p for p in pairs if p["domain"]==domain]
        report[domain] = dict(train=describe(data), held=describe([h for h in held if h["domain"]==domain]),
                              pairs=compare(data))
    if args.snapshot:
        snap = read(args.snapshot)
        require(snap["manifest"]==MANIFEST,"Wrong training snapshot")
        report["evaluations"] = {}
        for path in snap["evaluations"]:
            sha = snap["files"][path]
            require(re.fullmatch("[0-9a-f]{64}",sha),"Invalid object hash")
            obj = args.snapshot.parent/"objects"/sha
            require(digest(obj)==sha,"Changed evaluation")
            payload = read(obj)
            result = slices(held,payload["rows"])
            require(result["full"]==payload["metrics"]==snap["evaluations"][path],"Changed primary scores")
            report["evaluations"][path] = result
    print(json.dumps(report,sort_keys=True,indent=2))


if __name__=="__main__":
    main()
