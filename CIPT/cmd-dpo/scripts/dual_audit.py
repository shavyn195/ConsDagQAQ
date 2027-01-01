"""Verify both ordered streams offline. Never promote the raw or repaired sets by count alone."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import re
import time

import _bootstrap
from cmdpo import data
import curate4060 as edits
import repair4060 as repair
import review4060 as rev
import rtmed5090 as rt
import rules4060 as rules
from common.provenance import fingerprint_files
from rtmed5090 import check, read, QUOTAS

ROOT = Path("runs/local4060/dual_v1")
LOCAL = rev.SOURCE
REMOTE = ROOT/"remote"
START = 32000000
OTHER_EVAL = Path("data/processed/rtx5090_v1/cmdpo/eval.jsonl")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def classify(row, tok, source_version=None):
    """Verify the historical ledger separately from eligibility for the training tokenizer."""
    if row["status"] != "accepted":
        return row["status"], None
    pair = row["pair"]
    prompt = data.prompt_ids(tok, pair["system_prompt"], pair["query"])
    if hasattr(prompt, "keys"):
        prompt = prompt["input_ids"]
    check(isinstance(prompt, list) and prompt and isinstance(prompt[0], int), "Invalid prompt IDs")
    outputs = [pair[s]["text"] for s in rev.SIDES] + [row["sft"]["target_with_trace"]]
    sizes = [len(tok.encode(text, add_special_tokens=False))+1 for text in outputs]
    lengths = [len(prompt)+s for s in sizes]
    # In the frozen vLLM generator Transformers 5.19 returned a BatchEncoding
    # with input_ids and attention_mask. Only its historical *count* used len(mapping).
    old_prefix = 2 if source_version == "5.19.0" else len(prompt)
    old = "accepted" if old_prefix+max(sizes) <= rev.LIMIT else "overlength"
    if max(lengths) <= rev.LIMIT:
        check(old == "accepted", "Unexpected source rejection")
        return old, None
    return old, dict(id=pair["id"], domain=pair["domain"], seed=pair["seed"], limit=rev.LIMIT,
                     source_version=source_version, source_status=old, prompt_tokens=len(prompt),
                     lengths=dict(zip(("chosen", "rejected", "sft"), lengths)), reason="overlength")


def replay_prefix(folder, d, counter, start, client, tok, pinned=None, *, source_version=None, excluded=None):
    counts = Counter()
    kept = []
    hashes = {}
    for i in range(counter["world_trials"]):
        key = f"raw/{d}/{i:07d}.json"
        raw = (folder/key).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if pinned is not None:
            check(digest == pinned[key], f"Changed evidence: {key}")
        hashes[key] = digest
        row = rev.stream.replay(json.loads(raw), d, start+i, client)
        status, problem = classify(row, tok, source_version)
        counts[status] += 1
        if problem:
            if excluded is not None:
                excluded.append(dict(problem, sha256=digest))
        elif status == "accepted":
            kept.append(row)
    check(counts == Counter(counter["reasons"]) and counts["accepted"] == counter["retained"],
          f"Progress mismatch in {folder}/{d}")
    return kept, hashes


def selected(tok, out):
    selection = read(REMOTE/"selection.json")
    local = rt.validate_prefix(selection["local"])
    rev.identity(LOCAL)
    check(rt.local_prefix(LOCAL)["sha256"] == local["sha256"], "Local identity changed")
    identity = read(REMOTE/"experiment.identity.json")
    check(sha(REMOTE/"experiment.identity.json") == selection["identity_sha256"]
          and identity == read(ROOT/"preflight.json")
          and identity["code"] == fingerprint_files(rt.source_files())
          and identity["model"] == rt.NAME and identity["seed"] == rt.START
          and identity["targets"] == QUOTAS and identity["local_identity"] == rt.LOCAL_ID,
          "Changed 5090 code or identity")
    evidence = {"4060": {}, "5090": {}}
    records, excluded, shortfall = [], [], {}
    for d, n in QUOTAS.items():
        a, b = local[d], selection["remote"][d]
        check(a["world_trials"]+b["world_trials"] <= rt.CAP[d], "Candidate budget exceeded")
        first, hashes = replay_prefix(LOCAL, d, a, START, rev.ReplayOnly(), tok, excluded=excluded)
        evidence["4060"].update(hashes)
        second, hashes = replay_prefix(REMOTE, d, b, rt.START, rt.Client(), tok, selection["raw_sha256"],
                                       source_version=identity["versions"]["transformers"], excluded=excluded)
        evidence["5090"].update(hashes)
        take = selection["take_remote"][d]
        check(0 <= take <= b["retained"] and len(first)+take == n, "Incomplete combined quota")
        shortfall[d] = max(0, take-len(second))
        records.extend(first + second[:take])
    check(evidence["5090"] == selection["raw_sha256"], "Unexpected or missing file")
    check(len({r["pair"]["id"] for r in records}) == len(records) == sum(QUOTAS.values())-sum(shortfall.values()),
          "Repeated pair or incorrect counts")
    rev.save(out/"length_review.json", dict(excluded=excluded, shortfall=shortfall))
    rev.save(out/"raw_sha256.json", evidence)
    rev.save(out/"boundaries.json", dict(selection_sha256=sha(REMOTE/"selection.json"),
             config=identity, local=local, take_remote=selection["take_remote"]))
    return records


def candidate(row, tok, patches, log):
    d = row["domain"]
    detail, pair, target = repair.propose(row, tok)
    log["repair"] = detail
    needs_review = bool(detail["flags"])
    if pair is None:
        if d == "travel" and detail["pair_error"] not in ("chosen.missing_visit_time", "chosen.no_departure_anchor"):
            raise repair.Unresolved(detail["pair_error"] or "unresolved")
        extra = {}
        log["supplement"] = extra
        pair, target = (rules.route_candidate if d == "travel" else rules.bundle_candidate)(row, tok, extra)
        needs_review = d == "retail" or bool(extra["reconciliation"]["flags"])
        rules.audit_row(row, pair, target, tok, needs_review)
    if needs_review:
        patch = patches.get(pair["id"])
        if not patch:
            log["pending"] = dict(pair=pair, winner=target, candidate_sha256=edits.signature(pair, target))
            raise repair.Unresolved("request_review")
        pair, target = edits.edit(pair, target, patch)
        log["patch"] = patch
    redundant = edits.validate(pair, target, row, tok)
    repair.require(not redundant, "redundant_product")
    return pair, target


def reconcile(rows, out, tok, sheets):
    held = list(rev.eval_rows(START))
    prior = data.read_jsonl(OTHER_EVAL)
    check(len(held) == len(prior) == 320, "Unexpected evaluation split")
    blocked = set().union(*(rev.signatures(r) for r in held+prior))
    patches = {}
    for sheet in sheets:
        with sheet.open(encoding="utf8") as f:
            for patch in csv.DictReader(f, delimiter="\t"):
                check(patch["pair_id"] not in patches, "Conflicting patches")
                patches[patch["pair_id"]] = patch
    seen, raw_seen = set(), set()
    logs, kept, pending, binding = [], [], [], []
    for row in rows:
        p = row["pair"]
        d = row["domain"]
        src = "4060" if row["seed"] < rt.START else "5090"
        report, _ = rev.process(row, tok, blocked, raw_seen)
        item = dict(source=src, domain=d, id=p["id"], raw=report)
        logs.append(item)
        binding.append(dict(id=p["id"], source=src, model=row["model"], seed=p["seed"],
                            domain=d, raw_pair_sha256=edits.signature(p, row["sft"])))
        try:
            new, target = candidate(row, tok, patches, item)
            keys = rev.signatures(new)
            repair.require(not keys & blocked, "heldout_overlap")
            repair.require(not keys & seen, "duplicate")
            seen.update(keys)
            kept.append((new, target))
            item["status"] = "derived"
            item["derived_sha256"] = edits.signature(new, target)
        except repair.Unresolved as exc:
            item["status"] = str(exc)
            if "pending" in item:
                pending.append(item.pop("pending"))
    data.write_jsonl(out/"provenance.jsonl", binding)
    data.write_jsonl(out/"ledger.jsonl", logs)
    data.write_jsonl(out/"pending.jsonl", pending)
    data.write_jsonl(out/"quarantine.jsonl", [l for l in logs if l["status"] != "derived"])
    for variant, pairs in [("original", [(r["pair"], r["sft"]) for r in rows]), ("derived", kept)]:
        folder = out/variant
        data.write_jsonl(folder/"pairs.jsonl", [p for p, _ in pairs])
        data.write_jsonl(folder/"sft.jsonl", [t for _, t in pairs])
        data.write_jsonl(folder/"eval.jsonl", held)
        if variant == "original":
            # Paper verifier computes totals from the KB. Keep original failures visible.
            rev.save(folder/"manifest.json", dict(protocol="rtmed_v1", generation="dual_qwen_review",
                     verifier="paper_order_v10", target_reached=False, review_only=True))
            audit = rev.audit(folder, str(rev.stream.TOK), rev.LIMIT)
            rev.save(folder/"audit.json", audit)
            check(audit["ok"], str(audit["errors"][:4]))
        elif pairs:
            rev.validate_export(folder, blocked, tok)
    summary = {d: dict(Counter(l["status"] for l in logs if l["domain"] == d)) for d in QUOTAS}
    rev.save(out/"report.json", dict(production=False, raw=len(rows), derived=len(kept), domains=summary,
             by_source={k: rev.summarize([l["raw"] for l in logs if l["source"] == k]) for k in ("4060","5090")},
             dependencies=fingerprint_files([Path(__file__), Path(rev.__file__), Path(repair.__file__),
                      Path(rules.__file__), Path(edits.__file__), OTHER_EVAL, *sheets]),
             sha256={f.relative_to(out).as_posix():sha(f) for f in sorted(out.rglob("*")) if f.is_file()}))
    print(len(rows), "reviewed", len(kept), "separate derived pairs", summary, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--wait", action="store_true")
    ap.add_argument("--pilot", action="store_true", help="Small offline fixture only")
    ap.add_argument("--sheet", type=Path, action="append", default=[])
    args = ap.parse_args()
    check(re.fullmatch(r"[a-zA-Z0-9_-]+", args.label), "Unsafe label")
    out = ROOT/"audits"/args.label
    check(not out.exists(), "Choose a fresh label")
    if args.wait:
        check(not args.pilot, "Cannot wait for a pilot")
        from filelock import FileLock
        while not (REMOTE/"selection.json").is_file() or not (LOCAL/"PAUSE").is_file():
            time.sleep(60)
        check((LOCAL/"PAUSE").read_text().strip() == "DUAL_QUOTA_COMPLETE", "Manual pause")
        with FileLock(str(LOCAL/"generator.lock"), timeout=900):
            check((LOCAL/"stats.json").is_file(), "Local writers did not finish")
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(rev.stream.TOK, local_files_only=True)
    out.mkdir(parents=True)
    sheets = [Path("cmd-dpo/curation/checked-03.tsv"), *args.sheet]
    for trial in ("first", "repeat"):
        stage = out/trial
        stage.mkdir()
        if args.pilot:
            rev.identity(LOCAL)
            rows = []
            for d in QUOTAS:
                for i in range(250):
                    row = rev.stream.replay(read(LOCAL/"raw"/d/f"{i:07d}.json"), d, START+i, rev.ReplayOnly())
                    if rev.stream.eligible(row, tok) == "accepted":
                        rows.append(row)
        else:
            rows = selected(tok, stage)
        reconcile(rows, stage, tok, sheets)
    check(read(out/"first/report.json") == read(out/"repeat/report.json"), "Replays differ")
    rev.save(out/"verified.json", dict(pilot=args.pilot, review_only=True, report=sha(out/"first/report.json")))
    print("Independent replay identical. No automatic use of pending or quarantined rows.")


if __name__ == "__main__":
    main()
