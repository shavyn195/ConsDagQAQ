"""Apply individually reviewed request edits to frozen pairs, offline only."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re

import _bootstrap  # noqa: F401
import repair4060 as base
import review4060 as rev
import rules4060 as rules
from cmdpo import data, retail
from common.provenance import fingerprint_files

ROOT = Path("runs/local4060/curated")
PROTOCOL = "local4060_request_edits_v1"
check = rules.check


def signature(pair, winner):
    content = json.dumps([pair, winner], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


def pending(previous, supplement):
    result = {}
    for folder in (previous, supplement):
        for entry in data.read_jsonl(folder/"request_review.jsonl"):
            p = entry["pair"]
            if p:
                check(p["id"] not in result, "Ambiguous candidate")
                result[p["id"]] = (p, entry["winner"])
    return result


def edit(pair, winner, patch):
    """Only the query and provenance may differ. A changed source invalidates the edit."""
    check(pair["id"] == patch["pair_id"] and signature(pair, winner) == patch["candidate_sha256"],
          "Edit bound to a different source")
    q = patch["edited_query"]
    check(q and q == q.strip() and q != pair["query"] == winner["query"] and
          not re.search(r"\d|[<>$]|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|"
                        r"first|second|third|fourth|days?|weeks?|months?|hours?|minutes?)\b", q, re.I),
          "Invalid request or explicit quantity")
    travel = pair["domain"] == "travel"
    basis = "calendar_alignment" if travel else "profile_reconstruction"
    check(patch["basis"] == basis, "Wrong edit basis")
    if not travel:
        # Vocabulary of this fixed English edit sheet. Require exact feature coverage.
        text = q.casefold().replace("play offline", "offline-play").replace("offline play", "offline-play")
        text = text.replace("noise cancellation", "noise-cancelling")
        vocabulary = set().union(*retail.FEATURES.values())
        mentioned = {f for f in vocabulary if re.search(r"\b" + re.escape(f) + r"\b", text)}
        entities = {v for v in (*retail.BRANDS, *retail.RETAILERS) if re.search(r"\b"+v+r"\b", q)}
        check(mentioned == set(pair["profile"]["required_features"]) and entities == set(pair["prefs"]),
              "Profile mismatch for " + pair["id"])
    changes = dict(query=q, query_source=PROTOCOL, query_basis=basis)
    return dict(pair, **changes), dict(winner, **changes)


def redundant_keys(plan, inst):
    needed = set(inst["profile"]["required_features"])
    products = inst["kb"]["products"]
    covered = [set(products[x.db_lookup_key]["features"]) for x in plan.items]
    return [x.db_lookup_key for i, x in enumerate(plan.items)
            if needed <= set().union(*covered[:i], *covered[i+1:])]


def validate(p, t, raw, tok):
    d = p["domain"]
    inst = rev.world(d, p["seed"])
    plans = [rev.parse(p[s]["text"], d) for s in rev.SIDES]
    for cur, src in ((p, raw["pair"]), (t, raw["sft"])):
        check(all(cur[k] == src[k] for k in ("id", "seed", "domain", "prefs", "profile", "system_prompt")),
              "Original world changed")
    check(not base.query_flags(p, plans[0]) and p["query"] == t["query"], "Unresolved query "+p["id"])
    check(p["hard_ok"] is True and not rev.verify_pair(p, inst, plans)
          and p["chosen"]["text"] == t["target"] and t["target_with_trace"] == rev.summary_trace(plans[0], inst)
          and max(rev.lengths(p, t, tok)) <= rev.LIMIT, "Pair, trace or length mismatch")
    for side, plan in zip(rev.SIDES, plans):
        original = raw["pair"][side]
        result, _ = base.score(plan, inst, d)
        check(result == p[side] and result["verdict"]["hard"] == original["verdict"]["hard"]
              and plan == rev.fixed_fields(plan, inst["kb"], d == "travel", flight_times=True),
              "Wrong labels or fields")
        if d == "travel":
            check(base.real_visits(plan, inst), "Airport-only coverage")
    if d == "retail":
        check(base.categories(plans[0], inst["kb"]) == base.categories(plans[1], inst["kb"]),
              "Product categories changed")
        redundant = redundant_keys(plans[0], inst)
        if redundant:
            return redundant
    check(not base.audit_winner(t, inst, tok), "Winner failed")
    return []


def curate(folder, previous, supplement, sheet, out, tok):
    rules.verified_base(folder, previous)
    report = rev.read(supplement/"report.json")
    check(report["protocol"] == rules.PROTOCOL and report["production"] is False
          and report["source"] == folder.as_posix() and report["base"] == previous.as_posix()
          and report["evidence"] == fingerprint_files([Path(rules.__file__), previous/"report.json"])
          and all(rules.digest(supplement/name) == report["sha256"][name]
                  for name in ("request_review.jsonl", "extra/pairs.jsonl", "extra/audit.json"))
          and rev.read(supplement/"extra/audit.json")["ok"], "Inconsistent supplement")
    rows, _ = base.source_rows(folder, tok)
    raw = {row["pair"]["id"]:row for row in rows}
    inputs = pending(previous, supplement)
    with sheet.open(encoding="utf-8", newline="") as f:
        edits = list(csv.DictReader(f, delimiter="\t"))
    check(edits and len(edits) == len({x["pair_id"] for x in edits}), "Empty or duplicate edit sheet")
    held = data.read_jsonl(previous/"derived/eval.jsonl")
    other = data.read_jsonl(Path("data/processed/rtx5090_v1/cmdpo/eval.jsonl"))
    check(held == list(rev.eval_rows(32000000)) and len(other) == 320, "Wrong evaluation split")
    earlier = data.read_jsonl(previous/"derived/pairs.jsonl") + data.read_jsonl(supplement/"extra/pairs.jsonl")
    reserved = earlier + data.read_jsonl(previous/"winner_only.jsonl") + held + other
    blocked = set().union(*(rev.signatures(x) for x in reserved))
    seen = blocked.copy()
    ledger, kept, isolated = [], [], []
    for patch in edits:
        key = patch["pair_id"]
        p0, t0 = inputs[key]
        p, t = edit(p0, t0, patch)
        redundant = validate(p, t, raw[key], tok)
        keys = rev.signatures(p0) | rev.signatures(p)
        overlap = sorted({k for k, *_ in keys & seen})
        status = "redundant" if redundant else "overlap" if overlap else "edited"
        if status == "edited":
            seen.update(keys)
            kept.append((p, t))
        else:
            isolated.append(dict(pair=p, winner=t, status=status))
        ledger.append(dict(patch, original_query=p0["query"], domain=p["domain"], status=status,
                           redundant_keys=redundant, overlap=overlap, lengths=rev.lengths(p, t, tok),
                           failures=[k for k, ok in p["rejected"]["verdict"]["hard"].items() if not ok],
                           edits=rev.edit_profile(*[rev.parse(p[s]["text"], p["domain"]) for s in rev.SIDES])))
    out.mkdir(parents=True, exist_ok=False)
    dst = out/"edited"
    data.write_jsonl(dst/"pairs.jsonl", [p for p, _ in kept])
    data.write_jsonl(dst/"sft.jsonl", [t for _, t in kept])
    data.write_jsonl(dst/"eval.jsonl", held)
    data.write_jsonl(out/"isolated.jsonl", isolated)
    data.write_jsonl(out/"ledger.jsonl", ledger)
    check(list(zip(data.read_jsonl(dst/"pairs.jsonl"), data.read_jsonl(dst/"sft.jsonl"), strict=True)) == kept
          and data.read_jsonl(out/"isolated.jsonl") == isolated and data.read_jsonl(out/"ledger.jsonl") == ledger,
          "Serialized edits changed")
    audit = rev.validate_export(dst, blocked, tok)
    counts = {d:dict(Counter(x["status"] for x in ledger if x["domain"] == d)) for d in rev.stream.QUOTAS}
    report = dict(protocol=PROTOCOL, production=False, input=folder.as_posix(),
                  evidence=fingerprint_files([Path(__file__), sheet, supplement/"report.json"]),
                  domains=counts, reviewed=len(ledger), edited_pairs=audit["pairs"], prior_pairs=len(earlier),
                  sha256={f.relative_to(out).as_posix():rules.digest(f) for f in sorted(out.rglob("*")) if f.is_file()})
    rev.save(out/"report.json", report)
    print(counts, "additional", audit["pairs"], "isolated", len(isolated))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--review", default="checked-03")
    ap.add_argument("--base", default="v1-03")
    ap.add_argument("--rules", default="rules-03")
    ap.add_argument("--sheet", default="checked-03")
    args = ap.parse_args()
    if not all(re.fullmatch("[A-Za-z0-9_-]+", x) for x in vars(args).values()) or (ROOT/args.label).exists():
        ap.error("Use simple labels and a new output name")
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(rev.stream.TOK, local_files_only=True)
    curate(rev.ROOT/args.review, base.OUTPUT/args.base, rules.ROOT/args.rules,
           Path(__file__).resolve().parents[1]/"curation"/(args.sheet+".tsv"), ROOT/args.label, tok)


if __name__ == "__main__":
    main()
