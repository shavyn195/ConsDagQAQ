"""Offline additions to a sealed repair4060 run. No model calls or new worlds."""
import argparse
from collections import Counter
from copy import deepcopy
import hashlib
from pathlib import Path
import re

import _bootstrap  # noqa: F401
import repair4060 as base
import review4060 as rev
from cmdpo import data, verifier
from common.provenance import fingerprint_files

PROTOCOL = "local4060_rule_supplement_v1"
ROOT = Path("runs/local4060/rules")
VISITS = {"activity": 120, "restaurant": 60}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def verified_base(folder, previous):
    report = rev.read(previous/"report.json")
    check(report["source"] == folder.as_posix() and report["protocol"] == base.PROTOCOL
          and report["production"] is False and report["evidence"] == fingerprint_files(
              [Path(base.__file__), folder/"result/report.json"]), "Wrong repair or review version")
    files = {"ledger.jsonl", "request_review.jsonl", "winner_only.jsonl", "derived/audit.json",
             "derived/pairs.jsonl", "derived/sft.jsonl", "derived/eval.jsonl"}
    check(files == set(report["sha256"]) and all(
        digest(previous/f) == report["sha256"][f] for f in files), "Changed repair files")
    check(rev.read(previous/"derived/audit.json")["ok"], "Failed base audit")
    return data.read_jsonl(previous/"ledger.jsonl")


def complete_visits(plan, time_ok, kb):
    """Make planning proposals, never claim actual opening hours or visit times."""
    out, actions = deepcopy(plan), []
    for i, x in enumerate(out.items):
        if x.type == "flight" and not x.start_time and not x.end_time:
            flight = kb["flights"][x.db_lookup_key]
            # Use the same provisional slot as repair4060 for a missing return.
            # Do not infer an outbound, connecting or ambiguous service.
            base.require(time_ok and i == len(out.items)-1 and flight["to"] == kb["home"]
                         and sum((f["from"], f["to"]) == (flight["from"], kb["home"])
                                 for f in kb["flights"].values()) == 1, "no_departure_anchor")
            base.require(420 + flight["duration"] < 1440, "cross_midnight")
            x.start_time, x.end_time = "07:00", base.clock(420 + flight["duration"])
            actions.append([i, x.day, x.db_lookup_key, None, None, x.start_time, x.end_time])
            continue
        if x.type not in VISITS or (x.start_time and x.end_time):
            continue
        # A time negative must stand on explicit evidence, not on an invented gap.
        base.require(time_ok, "ambiguous_time_negative")
        duration = VISITS[x.type]
        if x.start_time:
            start = verifier._minutes(x.start_time)
        elif x.end_time:
            start = verifier._minutes(x.end_time) - duration
        elif x.type == "activity":
            start = 10 * 60
        else:
            # A meal before another visit starts earlier. Reconciliation then
            # applies the flight durations and travel matrix in original order.
            before_visit = any(y.day == x.day and y.type == "activity" for y in out.items[i+1:])
            start = (8 if before_visit else 13) * 60
        base.require(7*60 <= start and start+duration <= 22*60, "outside_visit_window")
        actions.append([i, x.day, x.db_lookup_key, x.start_time, x.end_time,
                        base.clock(start), base.clock(start+duration)])
        x.start_time, x.end_time = actions[-1][-2:]
    return out, actions


def check_visits(old, new):
    def visits(plan):
        return [x for x in plan.items if x.type in VISITS]
    before, after = visits(old), visits(new)
    base.require(len(before) == len(after), "visit_count")
    for x, y in zip(before, after):
        base.require((x.day, x.type, x.db_lookup_key) == (y.day, y.type, y.db_lookup_key),
                     "visit_changed")
        if x.start_time and x.end_time:
            continue
        a, b = verifier._minutes(y.start_time), verifier._minutes(y.end_time)
        base.require(a is not None and b is not None and 420 <= a < b <= 1320 and
                     b-a == VISITS[x.type], "outside_visit_window")
        base.require((not x.start_time or x.start_time == y.start_time) and
                     (not x.end_time or x.end_time == y.end_time), "partial_anchor_moved")


def route_candidate(row, tok, record):
    staged = deepcopy(row)
    kb = rev.world("travel", staged["pair"]["seed"])["kb"]
    record["proposed_slots"] = {}
    for side in rev.SIDES:
        obj = staged["pair"][side]
        plan, actions = complete_visits(rev.parse(obj["text"], "travel"), obj["verdict"]["hard"]["time"], kb)
        record["proposed_slots"][side] = actions
        obj["text"] = plan.render()
    base.require(any(record["proposed_slots"].values()), "no_missing_visits")
    log, p, target = base.propose(staged, tok)
    record["reconciliation"] = log
    base.require(p is not None, log["pair_error"])
    for side in rev.SIDES:
        check_visits(rev.parse(row["pair"][side]["text"], "travel"),
                     rev.parse(p[side]["text"], "travel"))
    p["edit_kind"] = "scheduled_visits"
    p["repair_protocol"] = target["repair_protocol"] = PROTOCOL
    return p, target


def check_bundle(a, b, kb):
    cats = base.categories(a, kb)
    base.require(cats == base.categories(b, kb) and all(n == 1 for n in cats.values()),
                 "different_or_repeated_categories")
    base.require(rev.edit_profile(a, b) == {"entities": 1, "items": 1}, "not_one_swap")


def bundle_candidate(row, tok, record):
    """Keep the source contrast intact. Never return a new negative or change the query."""
    src = row["pair"]
    inst = rev.world("retail", src["seed"])
    p = deepcopy(src)
    fixed = []
    record["fields"] = {}
    for side in rev.SIDES:
        orig = rev.parse(src[side]["text"], "retail")
        plan = rev.fixed_fields(orig, inst["kb"], False)
        record["fields"][side] = rev.changes(orig, plan)
        fixed.append(plan)
        p[side]["text"] = plan.render()
    check_bundle(*fixed, inst["kb"])
    base.require(not rev.verify_pair(p, inst, fixed), "label_or_score_changed")
    p.update(edit_kind="original_bundle_swap", repair_protocol=PROTOCOL)
    t = dict(row["sft"], target=fixed[0].render(), target_with_trace=rev.summary_trace(fixed[0], inst),
             trace_source="derived_kb_summary_v1", repair_protocol=PROTOCOL)
    record["flags"] = sorted(base.query_flags(src, fixed[0]))
    record["lengths"] = rev.lengths(p, t, tok)
    base.require(max(record["lengths"]) <= rev.LIMIT, "overlength")
    return p, t


def audit_row(row, p, t, tok, pending):
    src = row["pair"]
    d = src["domain"]
    inst = rev.world(d, src["seed"])
    fields = ("id", "seed", "domain", "profile", "prefs", "query", "system_prompt")
    check(all(obj[k] == original[k] for obj, original in ((p, src), (t, row["sft"])) for k in fields)
          and t["repair_protocol"] == p["repair_protocol"] == PROTOCOL and p["hard_ok"] is True,
          "Source or protocol changed")
    plans = [rev.parse(p[s]["text"], d) for s in rev.SIDES]
    check(not rev.verify_pair(p, inst, plans) and t["target"] == p["chosen"]["text"]
          and t["target_with_trace"] == rev.summary_trace(plans[0], inst)
          and max(rev.lengths(p, t, tok)) <= rev.LIMIT, "Bad pair, trace or length")
    for s, plan in zip(rev.SIDES, plans):
        original = rev.parse(src[s]["text"], d)
        scored, _ = base.score(plan, inst, d)
        check(scored == p[s] and scored["verdict"]["hard"] == src[s]["verdict"]["hard"],
              "Changed hard constraints")
        if d == "travel":
            check_visits(original, plan)
            check(base.real_visits(plan, inst) and plan == rev.fixed_fields(
                plan, inst["kb"], True, flight_times=True), "Bad visit or database fields")
        else:
            check(plan == rev.fixed_fields(original, inst["kb"], False), "Substituted product")
    if d == "travel":
        check(bool(base.audit_winner(t, inst, tok)) == pending, "Incorrect travel routing")
    else:
        check_bundle(*plans, inst["kb"])
        check(pending and src["delta_v"] == p["delta_v"] and src["delta_v_norm"] == p["delta_v_norm"],
              "Retail bundles require review")


def run(folder, previous, out, tok):
    ledger = verified_base(folder, previous)
    rows, _ = base.source_rows(folder, tok)
    held = data.read_jsonl(previous/"derived/eval.jsonl")
    other = data.read_jsonl(Path("data/processed/rtx5090_v1/cmdpo/eval.jsonl"))
    check(held == list(rev.eval_rows(32000000)) and len(other) == 320, "Unexpected held-out split")
    blocked = set().union(*(rev.signatures(x) for x in held+other))
    prior = data.read_jsonl(previous/"derived/pairs.jsonl")
    winners = data.read_jsonl(previous/"winner_only.jsonl")
    reserved = set().union(*(rev.signatures(x) for x in prior+winners))
    used = reserved.copy()
    logs, added, pending = [], [], []
    for row, old in zip(rows, ledger, strict=True):
        src = row["pair"]
        check(src["id"] == old["id"], "Base ledger order mismatch")
        travel = src["domain"] == "travel"
        # Supplement only. Never double-count earlier pairs or replace a standalone winner.
        if old["status"] in ("pairs", "overlap"):
            continue
        if travel and old["pair_error"] not in ("chosen.missing_visit_time", "chosen.no_departure_anchor"):
            continue
        if not travel and not old["pair_error"]:
            continue
        rec = dict(id=src["id"], domain=src["domain"], previous=old["status"],
                   previous_error=old["pair_error"])
        logs.append(rec)
        try:
            p, t = (route_candidate if travel else bundle_candidate)(row, tok, rec)
            keys = rev.signatures(p)
            base.require(not keys & blocked, "held_out_overlap")
            if travel:
                base.require(not keys & used, "duplicate")
            if not travel or rec["reconciliation"]["flags"]:
                rec["status"] = "request_review"
                pending.append(dict(pair=p, winner=t, suggestion=base.review_request(t),
                                    reason="query_flags" if travel else "original_bundle_scope"))
            else:
                rec["status"] = "extra_pair"
                used.update(keys)
                added.append((p, t))
        except base.Unresolved as err:
            rec.update(status="quarantine", reason=str(err))
    out.mkdir(parents=True, exist_ok=False)
    extra = out/"extra"
    extra.mkdir()
    data.write_jsonl(extra/"pairs.jsonl", [p for p, _ in added])
    data.write_jsonl(extra/"sft.jsonl", [t for _, t in added])
    data.write_jsonl(extra/"eval.jsonl", held)
    data.write_jsonl(out/"request_review.jsonl", pending)
    data.write_jsonl(out/"ledger.jsonl", logs)
    audit = rev.validate_export(extra, blocked | reserved, tok)
    by_id = {r["pair"]["id"]:r for r in rows}
    exported = list(zip(data.read_jsonl(extra/"pairs.jsonl"), data.read_jsonl(extra/"sft.jsonl"), strict=True))
    queued = data.read_jsonl(out/"request_review.jsonl")
    check(exported == added and queued == pending and data.read_jsonl(out/"ledger.jsonl") == logs,
          "Serialized supplement mismatch")
    for flag, entries in ((False, exported), (True, [(x["pair"], x["winner"]) for x in queued])):
        for p, t in entries:
            check(not rev.signatures(t) & blocked, "Held-out overlap")
            audit_row(by_id[p["id"]], p, t, tok, flag)
    stats = {d:dict(Counter(x["status"] for x in logs if x["domain"] == d)) for d in rev.stream.QUOTAS}
    report = dict(protocol=PROTOCOL, production=False, source=folder.as_posix(), base=previous.as_posix(),
                  evidence=fingerprint_files([Path(__file__), previous/"report.json"]),
                  domains=stats, prior_pairs=len(prior), extra_pairs=audit["pairs"],
                  total_distinct_pairs=len(prior)+audit["pairs"], pending=len(queued),
                  reasons=dict(Counter(x["reason"] for x in logs if "reason" in x)),
                  sha256={f.relative_to(out).as_posix():digest(f) for f in sorted(out.rglob("*")) if f.is_file()})
    rev.save(out/"report.json", report)
    print(stats, "base", len(prior), "additional", audit["pairs"], "pending", len(queued))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--review", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--label", required=True)
    args = ap.parse_args()
    if not all(re.fullmatch("[a-zA-Z0-9_-]+", x) for x in vars(args).values()):
        ap.error("Use a single label per input")
    if (ROOT/args.label).exists():
        ap.error("Choose a fresh output label")
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(rev.stream.TOK, local_files_only=True)
    run(rev.ROOT/args.review, base.OUTPUT/args.base, ROOT/args.label, tok)


if __name__ == "__main__":
    main()
