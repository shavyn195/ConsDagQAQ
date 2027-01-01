"""Read-only accounting of a completed dual RT-MED audit, never a training release."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

QUOTAS = {"travel": 896, "retail": 704}
CAPS = {"travel": 20000, "retail": 16000}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def records(path):
    with path.open(encoding="utf8") as f:
        for line in f:
            yield json.loads(line)


def verify_files(root):
    cert = read(root/"verified.json")
    require(cert.get("pilot") is False and cert.get("review_only") is True, "Expected full joint audit")
    for trial in ("first", "repeat"):
        folder = root/trial
        require(digest(folder/"report.json") == cert["report"], "Report mismatch")
        report = read(folder/"report.json")
        paths = report["sha256"]
        expected = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()}
        require(set(paths) == expected-{"report.json"}, "Unbound or missing files")
        for name, value in paths.items():
            require(digest(folder/name) == value, "Changed file: "+name)
    return report


def budget(domain, raw, kept, tested):
    target = QUOTAS[domain]
    require(0 <= kept <= raw <= target and raw <= tested <= CAPS[domain], "Invalid counts")
    left = CAPS[domain]-tested
    gap = target-kept
    return dict(target=target, raw=raw, derived=kept, gap=gap, tested=tested,
                remaining_cap=left, observed_fraction=kept/tested if tested else None,
                required_fraction=gap/left if left else None, insufficient_even_at_full_yield=gap > left)


def summarize(root, selection):
    report = verify_files(root)
    folder = root/"first"
    bound = read(folder/"boundaries.json")
    require(digest(selection) == bound["selection_sha256"], "Different source selection")
    selected = read(selection)
    require(selected["local"] == bound["local"] and selected["take_remote"] == bound["take_remote"],
            "Different boundaries")
    length = read(folder/"length_review.json")
    provenance = list(records(folder/"provenance.jsonl"))
    ledger = {r["id"]: r for r in records(folder/"ledger.jsonl")}
    require(len(ledger) == len(provenance) == report["raw"], "Incorrect ledger size")
    require([x["id"] for x in provenance] == list(ledger), "Provenance mismatch")
    by_id = {r["id"]: r for r in provenance}
    for rid, row in ledger.items():
        source = by_id[rid]
        require(source["source"] == row["source"] and source["source"] in ("4060", "5090")
                and source["domain"] == row["domain"] and row["domain"] in QUOTAS
                and source["seed"] == row["raw"]["seed"], "Incorrect source, seed or domain")
    result = dict(review_only=True, report_sha256=digest(folder/"report.json"),
                  selection_sha256=digest(selection), length_review=length, domains={}, variants={})
    for domain in QUOTAS:
        sources = {}
        for name, key in [("4060", "local"), ("5090", "remote")]:
            entries = [r for r in ledger.values() if r["source"] == name and r["domain"] == domain]
            sources[name] = dict(tested=selected[key][domain]["world_trials"], selected=len(entries),
                                 kept=sum(r["status"] == "derived" for r in entries),
                                 status=dict(Counter(r["status"] for r in entries)))
        row = budget(domain, *(sum(s[k] for s in sources.values()) for k in ("selected", "kept", "tested")))
        require(row["target"]-row["raw"] == length["shortfall"][domain], "Wrong shortfall")
        result["domains"][domain] = dict(row, sources=sources)
    for name in ("original", "derived"):
        dest = folder/name
        strict = name == "derived"
        expected = [r for r in ledger.values() if not strict or r["status"] == "derived"]
        audit = read(dest/"audit.json")
        require(audit["ok"] and audit["train_eval_overlap"] == 0 and audit["eval"] == 320,
                "Invalid audit or split")
        require(digest(dest/"eval.jsonl") == digest(folder/"original/eval.jsonl"), "Evaluation changed")
        if strict:
            require(not any(audit["stated_total_mismatches"].values()), "Incorrect total")
        queries, violations, traces, edits = Counter(), Counter(), Counter(), Counter()
        for r, p, t in zip(expected, records(dest/"pairs.jsonl"), records(dest/"sft.jsonl"), strict=True):
            require(r["id"] == p["id"] and r["domain"] == p["domain"] and
                    r["raw"]["seed"] == p["seed"] and p["chosen"]["text"] == t["target"]
                    and t["target_with_trace"] and all(p[k] == t[k] for k in
                    ("domain", "seed", "query", "system_prompt", "profile", "prefs")), "SFT mismatch")
            require(p["chosen"]["verdict"]["feasible"] and not p["rejected"]["verdict"]["feasible"],
                    "Incorrect orientation")
            key = "derived_sha256" if strict else "raw_pair_sha256"
            data = json.dumps([p, t], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
            require(hashlib.sha256(data.encode()).hexdigest() == (r if strict else by_id[r["id"]])[key],
                    "Wrong pair binding")
            queries[p["domain"], " ".join(p["query"].casefold().split())] += 1
            edits[p["domain"]+"/"+p.get("query_source", "original")] += 1
            violations[p["domain"]+"/"+",".join(sorted(k for k, ok in
                       p["rejected"]["verdict"]["hard"].items() if not ok))] += 1
            traces[t.get("trace_source", r["raw"]["original_trace_status"])] += 1
        require(len(expected) == audit["pairs"] == audit["sft"] == report["derived" if strict else "raw"],
                "Incorrect result size")
        require(not strict or len(queries) == len(expected), "Repeated derived queries")
        result["variants"][name] = dict(n=len(expected), repeated_queries=len(expected)-len(queries),
                  violations=dict(violations), trace_sources=dict(traces), query_sources=dict(edits),
                  **{k:audit[k] for k in ("lengths", "stated_total_mismatches", "travel_verifier_sensitivity")})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audit", type=Path)
    parser.add_argument("--selection", type=Path, default=Path("runs/local4060/dual_v1/remote/selection.json"))
    args = parser.parse_args()
    print(json.dumps(summarize(args.audit, args.selection), indent=2, sort_keys=True))
