"""Offline audit of a pinned prefix of the local 4060 stream. No model calls."""
import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import re
import shutil

import _bootstrap
from audit_data import audit, edit_profile
from cmdpo import data, retail, schema, synthesis, verifier
from common.provenance import fingerprint_files
import local4060_rtmed as stream

SOURCE = Path("data/processed/cmdpo/local4060_v2")
ROOT = Path("runs/local4060/reviews")
SIDES = ("chosen", "rejected")
LIMIT = 4096


class ReplayOnly:
    model = stream.MODEL

    def complete(self, *args, **kwargs):
        raise RuntimeError("Offline review only")


def read(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf8")


def freeze(source, dest):
    """The generator commits each JSON by rename, then publishes its progress."""
    dest.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(source / "experiment.identity.json", dest / "experiment.identity.json")
    for domain in stream.QUOTAS:
        marker = f"{domain}.progress.json"
        shutil.copyfile(source / marker, dest / marker)
        folder = dest / "raw" / domain
        folder.mkdir(parents=True)
        for i in range(read(dest / marker)["world_trials"]):
            path = folder / f"{i:07d}.json"
            shutil.copyfile(source / "raw" / domain / path.name, path)


def identity(source):
    run = read(source / "experiment.identity.json")
    here = Path(stream.__file__).resolve().parent
    files = [Path(stream.__file__), here/"prepare_rtmed.py", here/"audit_data.py",
             here.parents[1]/"common/tongyi_judge.py", *sorted((here.parent/"cmdpo").glob("*.py")),
             *sorted(stream.TOK.glob("*.json"))]
    expected = dict(model=stream.MODEL, weights=stream.WEIGHTS, options=stream.OPTIONS,
                    targets=stream.QUOTAS, version="0.9.0", world_seed=32000000,
                    digest="3f89479257f0c8c72b85d1f8a1bd88ccaabcfcccbbcc426ed272f18c5ce9ec25",
                    code=fingerprint_files(files))
    if run != expected:
        raise ValueError("Unexpected generator, dependencies, tokenizer or world identity")
    return run


def world(domain, seed):
    if domain not in stream.QUOTAS:
        raise ValueError(domain)
    return (synthesis if domain == "travel" else retail).build_instance(seed)


def parse(text, domain):
    obj, error = (schema if domain == "travel" else retail).parse_plan(text)
    if error or obj.render() != text:
        raise ValueError(error or "Noncanonical plan")
    return obj


def fixed_fields(plan, kb, travel, *, flight_times=False):
    """Keys and order are authoritative. No substitution, booking or invented departure."""
    out = deepcopy(plan)
    for x in out.items:
        table = synthesis.TYPE_TABLE[x.type] if travel else "products"
        entry = kb[table][x.db_lookup_key]
        # Travel parser canonicalizes all numeric prices to float, including capped prices.
        x.stated_price = float(entry["price"]) if travel else entry["price"]
        if not travel:
            x.name = entry["name"]
        elif x.type == "flight":
            x.name = f"Flight from {entry['from']} to {entry['to']}"
            if flight_times and x.start_time:
                end = verifier._minutes(x.start_time) + entry["duration"]
                if end < 1440:
                    x.end_time = f"{end//60:02d}:{end%60:02d}"
        else:
            # The travel database has no names. Use neutral descriptions without invented attributes.
            x.name = f"{x.type.title()} in {entry['city']}"
    out.total_stated_cost = round(sum(x.stated_price for x in out.items), 2)
    if travel:
        out.destinations_visited = list(dict.fromkeys(
            city for x in out.items if (city := verifier.item_location(x, kb)) != kb["home"]))
    return out


def changes(a, b):
    result = {}
    for i, (x, y) in enumerate(zip(a.items, b.items, strict=True)):
        for k, old in asdict(x).items():
            new = getattr(y, k)
            if old != new:
                result[f"items.{i}.{k}"] = [old, new]
    for k in ("total_stated_cost", "destinations_visited"):
        if getattr(a, k, None) != getattr(b, k, None):
            result[k] = [getattr(a, k), getattr(b, k)]
    return result


def itinerary(plan, inst, *, allow_time_violation=False):
    """Additional completeness diagnostics. Never replace the frozen paper verifier."""
    kb, profile = inst["kb"], inst["profile"]
    xs, home = plan.items, kb["home"]
    errors = set()
    if xs[0].type != "flight" or kb["flights"][xs[0].db_lookup_key]["from"] != home:
        errors.add("missing_outbound")
    if xs[-1].type != "flight" or verifier.item_location(xs[-1], kb) != home:
        errors.add("missing_final_return")
    if xs[0].day != 1 or xs[-1].day != profile["days"] or any(
            not 1 <= x.day <= profile["days"] for x in xs):
        errors.add("date_window")
    if any(x.day > y.day for x, y in zip(xs, xs[1:])):
        errors.add("day_order")
    if sorted(x.day for x in xs if x.type == "hotel") != list(range(1, profile["days"])):
        errors.add("hotel_nights")
    if len({tuple(vars(x).values()) for x in xs}) != len(xs):
        errors.add("duplicate_event")
    last = None
    for i, x in enumerate(xs):
        city = verifier.item_location(x, kb)
        arrival_city = city
        if x.type == "flight":
            flight = kb["flights"][x.db_lookup_key]
            arrival_city = flight["from"]
            if i < len(xs)-1 and city == home:
                errors.add("premature_return")
            if i and flight["from"] == home:
                errors.add("extra_departure")
        if not x.start_time or not x.end_time:
            if x.type != "hotel" or x.start_time or x.end_time:
                errors.add("missing_time")
            continue
        start = x.day * 1440 + verifier._minutes(x.start_time)
        end = x.day * 1440 + verifier._minutes(x.end_time)
        if end <= start:
            errors.add("nonpositive_duration")
        if x.type == "flight" and end - start != flight["duration"]:
            errors.add("flight_duration")
        if last and not allow_time_violation:
            prev_end, prev_city = last
            gap = start - prev_end
            if gap < kb["travel_time"][f"{prev_city}|{arrival_city}"]:
                errors.add("transit_to_origin")
            if gap < kb["travel_time"][f"{prev_city}|{city}"]:
                errors.add("timed_gap")
        last = end, city
    # An untimed hotel is still a real night. Check its city against the overnight gap.
    for x in xs:
        if x.type != "hotel":
            continue
        city = verifier.item_location(x, kb)
        same = [y for y in xs if y.day == x.day and y.type != "hotel" and y.end_time]
        nxt = [y for y in xs if y.day == x.day + 1 and y.type != "hotel" and y.start_time]
        if same and nxt and not allow_time_violation:
            a, b = same[-1], nxt[0]
            start = verifier.item_location(a, kb)
            stop = (kb["flights"][b.db_lookup_key]["from"] if b.type == "flight"
                    else verifier.item_location(b, kb))
            gap = 1440 + verifier._minutes(b.start_time) - verifier._minutes(a.end_time)
            if gap < kb["travel_time"][f"{start}|{city}"] + kb["travel_time"][f"{city}|{stop}"]:
                errors.add("overnight_transit")
    return errors


def verify_pair(pair, inst, plans):
    """Recompute all labels. Changing a severity, even without flipping the sign, is disallowed."""
    travel = pair["domain"] == "travel"
    kb, profile = inst["kb"], inst["profile"]
    verify = verifier.verify_travel if travel else retail.verify_retail
    score = verifier.soft_score if travel else retail.soft_score
    issues = set()
    for side, plan in zip(SIDES, plans, strict=True):
        v = verify(plan, profile, kb)
        if v.to_json() != pair[side]["verdict"] or v.feasible != (side == "chosen"):
            issues.add(side + ".verdict_changed")
        if score(plan, inst["prefs"], kb) != pair[side]["soft"]:
            issues.add(side + ".soft_changed")
        if side == "rejected":
            norm = verify(plan, profile, kb, severity_mode="normalized")
            if v.delta_v <= 0 or v.delta_v != pair["delta_v"] or norm.delta_v != pair["delta_v_norm"]:
                issues.add("rejected.severity_changed")
        if travel:
            issues.update(side+"."+e for e in itinerary(plan, inst, allow_time_violation=(
                side == "rejected" and not pair[side]["verdict"]["hard"]["time"])))
            if side == "chosen" and not verify(plan, profile, kb, validation="robustness").feasible:
                issues.add("chosen.robustness")
        elif len({x.db_lookup_key for x in plan.items}) != len(plan.items):
            issues.add(side + ".duplicate_product")
    return issues


def summary_trace(plan, inst):
    """Derived, winner-only SFT evidence. The inference prompt does not contain a draft."""
    p, kb = inst["profile"], inst["kb"]
    cost = f"Database cost ${plan.total_stated_cost:.2f} within ${p['budget']:.2f}."
    if "products" in kb:
        keys = [x.db_lookup_key for x in plan.items]
        witnesses = [f"{feature}: " + next(k for k in keys if feature in kb["products"][k]["features"])
                     for feature in p["required_features"]]
        facts = "All product pairs are compatible. " + "; ".join(witnesses) + "."
    else:
        facts = ("Destinations: " + ", ".join(plan.destinations_visited) +
                 f". Return to {kb['home']} on day {plan.items[-1].day}.")
    return f"<think>{cost} {facts}</think>\n" + plan.render()

def eval_rows(seed):
    # Same held-out worlds as prepare_rtmed.export, without claiming target_reached.
    for domain, count in (("travel", 179), ("retail", 141)):
        idx = seed + 2_000_000
        for _ in range(count):
            inst = world(domain, idx)
            while inst is None:
                idx += 1
                inst = world(domain, idx)
            yield dict({k: inst[k] for k in ("seed", "system_prompt", "query", "profile", "prefs", "kb")},
                       domain=domain, id=f"{domain}_eval_{idx}")
            idx += 1


def signatures(row):
    kb = row.get("kb") or world(row["domain"], row["seed"])["kb"]
    kb_hash = hashlib.sha256(json.dumps(kb, sort_keys=True).encode()).hexdigest()
    return {(k, row["domain"], row[k]) for k in ("seed", "system_prompt")} | {
        ("query", row["domain"], " ".join(row["query"].casefold().split())),
        ("kb", row["domain"], kb_hash)}


def lengths(pair, target, tok):
    prefix = len(data.prompt_ids(tok, pair["system_prompt"], pair["query"]))
    answers = [pair[s]["text"] for s in SIDES] + [target["target_with_trace"]]
    return [prefix + len(tok.encode(s, add_special_tokens=False)) + 1 for s in answers]


def query_risks(text, domain):
    """Screen likely off-domain requests. Flags trigger review, not a new query or label."""
    if domain == "travel":
        patterns = {
            "calendar": r"\b(?:january|february|march|april|may|june|july|august|september|"
                        r"october|november|december|monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b",
            "duration": r"\b(?:weeks|months|end of the month)\b",
        }
    else:
        patterns = {
            "duplex_meaning": r"duplex (?:layout|communication)|(?:place|stay|stylish|peaceful|comfortable)"
                              r".{0,65}\bduplex\b|dual-channel|dual-use",
            "yield_meaning": r"(?:strong|excellent|high) returns|high-yield experiences",
            "category": r"\b(?:platform|shopping experience|store (?:near|that offers)|earbuds?)\b",
            "power": r"without (?:needing )?(?:power|electricity)",
            "brand_meaning": r"\bsci-fi\b|desert|dune[- ](?:theme|experience|aesthetic|location|universe)"
                             r"|(?:wood|birch) (?:finish|elements)|birch-inspired|cobalt (?:tones|colou?r)"
                             r"|colou?r, ideally cobalt|games .{0,25}dune",
            "retailer_as_device": r"(?:storewest|marketnorth|shopriver) (?:systems|devices)|"
                                  r"works well with my favorite store",
        }
    return {"query." + name for name, pattern in patterns.items() if re.search(pattern, text, re.I)}


def process(row, tok, held, seen):
    p, sft = row["pair"], row["sft"]
    domain = p["domain"]
    travel = domain == "travel"
    inst = world(domain, p["seed"])
    kb = inst["kb"]
    if not p["hard_ok"] or any(p[k] != inst[k] for k in ("profile", "prefs", "system_prompt")):
        raise ValueError("Source labels or world changed")
    if any(p[k] != sft[k] for k in ("domain", "seed", "query", "system_prompt", "profile", "prefs")):
        raise ValueError("SFT prompt mismatch")
    trace, target = schema.split_trace(sft["target_with_trace"])
    if not trace or target != sft["target"] or target != p["chosen"]["text"]:
        raise ValueError("Source SFT target mismatch")
    plans = [parse(p[s]["text"], domain) for s in SIDES]
    normalized = [fixed_fields(x, kb, travel) for x in plans]
    repaired = [fixed_fields(x, kb, travel, flight_times=True) for x in plans]
    before = verify_pair(p, inst, plans)
    after = verify_pair(p, inst, repaired)
    fields = {}
    for side, a, b in zip(SIDES, plans, repaired):
        fields[side] = changes(a, b)
        for k in fields[side]:
            name = k.split(".")[-1]
            if name in ("total_stated_cost", "stated_price", "destinations_visited") or (
                    name == "name" and not travel):
                before.add(side+"."+name)
    structural_ok = not after
    keyset = signatures(p)
    flags = query_risks(p["query"], domain)
    flags.update("eval_overlap."+k for k, *_ in keyset & held)
    flags.update("duplicate."+k for k, *_ in keyset & seen)
    if re.search(r"<\|.*?\|>|</?(?:think|plan|rationale)>", p["query"], re.I):
        flags.add("control_token")
    before.update(flags)
    after.update(flags)
    for plan in normalized:
        if plan != fixed_fields(parse(plan.render(), domain), kb, travel):
            raise ValueError("Non-idempotent normalization")
        if plan.total_stated_cost != round(sum(x.stated_price for x in plan.items), 2):
            raise ValueError("Accounting failure")
    record = dict(id=p["id"], domain=domain, seed=p["seed"], before=sorted(before),
                  structural_ok=structural_ok, proposed_changes=fields, original_lengths=lengths(p, sft, tok),
                  edits_before=edit_profile(*plans), edits_after=edit_profile(*repaired),
                  violations=[k for k, ok in p["rejected"]["verdict"]["hard"].items() if not ok],
                  original_trace_status="archived_unverified")
    if structural_ok:
        pair = deepcopy(p)
        for side, plan in zip(SIDES, repaired):
            pair[side]["text"] = plan.render()
        target = dict(sft, target=repaired[0].render(), target_with_trace=summary_trace(repaired[0], inst),
                      trace_source="derived_kb_summary_v1")
        record["lengths"] = lengths(pair, target, tok)
        if max(record["lengths"]) > LIMIT:
            after.add("overlength")
        elif after and all(e.startswith("query.") for e in after):
            # Preserve corrected outputs for human review even when the request is ambiguous.
            record["pending_query_review"] = dict(
                query=p["query"], chosen=pair["chosen"]["text"], rejected=pair["rejected"]["text"],
                target_with_trace=target["target_with_trace"])
    record["after"] = sorted(after)
    if after:
        # Keep price/name corrections for review, without writing any training labels or
        # speculative timing changes into the quarantined example.
        record["accounting_only"] = {s: z.render() for s, z in zip(SIDES, normalized)}
        return record, None
    seen.update(keyset)
    return record, (pair, target)


def validate_export(folder, held, tok):
    pairs = data.read_jsonl(folder/"pairs.jsonl")
    sft = data.read_jsonl(folder/"sft.jsonl")
    if len(pairs) != len(sft):
        raise ValueError("Unpaired export")
    seen = set()
    for p, target in zip(pairs, sft):
        if signatures(p) & (seen | held) or query_risks(p["query"], p["domain"]):
            raise ValueError(f"Duplicate or held-out overlap: {p['id']}")
        seen.update(signatures(p))
        travel = p["domain"] == "travel"
        inst = world(p["domain"], p["seed"])
        plans = [parse(p[s]["text"], p["domain"]) for s in SIDES]
        if verify_pair(p, inst, plans) or any(
                z != fixed_fields(z, inst["kb"], travel, flight_times=True) for z in plans):
            raise ValueError(f"Unresolved repair: {p['id']}")
        if (target["target_with_trace"] != summary_trace(plans[0], inst)
                or target["target"] != plans[0].render() or max(lengths(p, target, tok)) > LIMIT):
            raise ValueError(f"SFT export failed: {p['id']}")
    result = audit(folder, str(stream.TOK), LIMIT)
    save(folder/"audit.json", result)
    if not result["ok"]:
        raise ValueError(result["errors"][:5])
    return result


def summarize(log):
    return dict(source=len(log), strict_before=sum(not x["before"] for x in log),
                structural_after=sum(x["structural_ok"] for x in log),
                pending_query_review=sum("pending_query_review" in x for x in log),
                query_flagged=sum(any(e.startswith("query.") for e in x["after"]) for x in log),
                strict_after=sum(not x["after"] for x in log),
                quarantined=sum(bool(x["after"]) for x in log),
                before=dict(Counter(k for x in log for k in x["before"])),
                after=dict(Counter(k for x in log for k in x["after"])),
                violation_mix_before=dict(Counter("+".join(x["violations"]) for x in log)),
                violation_mix_after=dict(Counter("+".join(x["violations"]) for x in log if not x["after"])),
                max_tokens_before=max((max(x["original_lengths"]) for x in log), default=0),
                max_tokens_after=max((max(x["lengths"]) for x in log if not x["after"]), default=0))


def review(source, out, tok):
    run = identity(source)
    out.mkdir(parents=True, exist_ok=False)
    evals = list(eval_rows(run["world_seed"]))
    other_eval = Path("data/processed/rtx5090_v1/cmdpo/eval.jsonl")
    blocked = data.read_jsonl(other_eval)
    if len(blocked) != 320:
        raise ValueError("Expected 320 frozen 5090 evaluation rows")
    held = set().union(*(signatures(r) for r in evals + blocked))
    seen, kept, logs, hashes = set(), [], [], {}
    report = dict(protocol="local4060_derived_review_v1", production=False, source=run,
                  tokenizer=str(stream.TOK), max_length=LIMIT, eval_sizes=[len(evals), len(blocked)],
                  dependencies=fingerprint_files([Path(__file__), other_eval]), domains={})
    client = ReplayOnly()
    for d in stream.QUOTAS:
        progress = read(source / f"{d}.progress.json")
        start, reasons = len(logs), Counter()
        queries = Counter()
        if len(list((source/"raw"/d).glob("*.json"))) != progress["world_trials"]:
            raise ValueError(f"Unexpected snapshot size for {d}")
        for i in range(progress["world_trials"]):
            path = source / "raw" / d / f"{i:07d}.json"
            raw = path.read_bytes()
            hashes[path.relative_to(source).as_posix()] = hashlib.sha256(raw).hexdigest()
            row = stream.replay(json.loads(raw), d, run["world_seed"]+i, client)
            reason = stream.eligible(row, tok)
            reasons[reason] += 1
            if reason != "accepted":
                continue
            record, result = process(row, tok, held, seen)
            queries[" ".join(row["pair"]["query"].casefold().split())] += 1
            logs.append(record)
            if result is not None:
                kept.append(result)
        if (progress["target"] != stream.QUOTAS[d] or reasons["accepted"] != progress["retained"]
                or dict(reasons) != progress["reasons"]):
            raise ValueError(f"Progress mismatch for {d}")
        report["domains"][d] = dict(trials=progress["world_trials"],
                                     repeated_queries=sum(queries.values())-len(queries),
                                     **summarize(logs[start:]))
        print(d, report["domains"][d], flush=True)
    save(out/"raw_sha256.json", hashes)
    report["snapshot"] = str(source)
    report["source_files"] = fingerprint_files([source/"experiment.identity.json",
                                               *sorted(source.glob("*.progress.json"))])
    data.write_jsonl(out/"review.jsonl", logs)
    data.write_jsonl(out/"quarantine.jsonl", [x for x in logs if x["after"]])
    folder = out/"strict"
    data.write_jsonl(folder/"pairs.jsonl", [p for p, _ in kept])
    data.write_jsonl(folder/"sft.jsonl", [t for _, t in kept])
    data.write_jsonl(folder/"eval.jsonl", evals)
    result = validate_export(folder, held, tok)
    report.update(pairs=result["pairs"], sft=result["sft"], audit_ok=result["ok"],
                  quarantined=len(logs)-len(kept), sha256=result["sha256"],
                  evidence=fingerprint_files([out/"review.jsonl", out/"quarantine.jsonl",
                                              out/"raw_sha256.json", folder/"audit.json"]))
    save(out/"report.json", report)
    print("Verified", len(kept), "pairs and SFT targets. Review only.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--source", type=Path, help="Recheck a previous immutable source snapshot")
    args = ap.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]+", args.label):
        ap.error("Use a single label without path components")
    folder = ROOT / args.label
    folder.mkdir(parents=True, exist_ok=False)
    source = args.source
    if source is None:
        source = folder/"source"
        freeze(SOURCE, source)
    elif source.resolve() == SOURCE.resolve():
        ap.error("Omit --source to snapshot the live stream first")
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(stream.TOK, local_files_only=True)
    review(source, folder/"result", tok)


if __name__ == "__main__":
    main()
