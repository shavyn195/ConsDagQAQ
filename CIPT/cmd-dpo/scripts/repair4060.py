"""Reconcile a completed review4060 snapshot, never the live stream.

This is a separate, offline research derivative. Neither reconstructed schedules
nor re-scored baskets are original RT-MED outputs. No training manifest is made.
"""
import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
from itertools import combinations
from pathlib import Path
import re

import _bootstrap  # noqa: F401
import review4060 as review
from cmdpo import data, retail, schema, verifier
from common.provenance import fingerprint_files

OUTPUT = Path("runs/local4060/repairs")
PROTOCOL = "local4060_reconciled_v1"


class Unresolved(Exception):
    """Do not guess a missing fact or change a negative into a positive."""


def require(ok, reason):
    if not ok:
        raise Unresolved(reason)


def clock(t):
    return f"{t//60:02d}:{t%60:02d}"


def reconcile_route(plan, inst, *, preserve_time_error=False):
    """Propose a schedule in the same world with the original day and visit order.

    No reference plan. Reuse a uniquely evidenced hotel in the same city.
    A new leg is allowed only for a unique direct home link in the catalog.
    Such completions are proposed schedules, explicitly separated from repairs.
    """
    kb, days = inst["kb"], inst["profile"]["days"]
    home = kb["home"]
    flights = kb["flights"]
    actions = []
    visits = defaultdict(list)
    hotels = {}
    options = defaultdict(set)
    require(all(a.day <= b.day for a, b in zip(plan.items, plan.items[1:])), "day_order")
    xs = deepcopy(plan.items)
    if (xs[-1].day == days+1 and xs[-1].type == "flight"
            and flights[xs[-1].db_lookup_key]["to"] == home):
        actions.append(["move_return", days+1, days, xs[-1].db_lookup_key])
        xs[-1].day = days
    # A final-day flight followed by a night cannot fit before going home.
    # Move the whole arrival/stay block only when the previous night is empty.
    final = [x for x in xs if x.day == days]
    if (days > 1 and len(final) >= 2 and final[0].type == "flight"
            and final[1].type == "hotel"
            and flights[final[0].db_lookup_key]["from"] != home
            and verifier.item_location(final[0], kb) == verifier.item_location(final[1], kb)
            and not any(x.day == days-1 and x.type == "hotel" for x in xs)):
        actions.append(["advance_arrival_and_stay", days, days-1, final[0].db_lookup_key,
                        final[1].db_lookup_key])
        final[0].day = final[1].day = days-1
    for x in xs:
        require(1 <= x.day <= days, "date_window")
        if x.type == "hotel":
            if x.day == days:
                # The trip ends at home. A check-in that night is outside the contract.
                actions.append(["remove_post_trip_night", x.day, x.db_lookup_key])
                continue
            require(x.day not in hotels, "ambiguous_hotel")
            hotels[x.day] = x
            options[verifier.item_location(x, kb)].add(x.db_lookup_key)
            if x.start_time or x.end_time:
                actions.append(["night_record", x.day, x.db_lookup_key])
                x.start_time = x.end_time = None
        else:
            visits[x.day].append(x)
    timed = [x for day in range(1, days+1) for x in visits[day]]
    require(timed and timed[0].day == 1 and timed[0].type == "flight"
            and flights[timed[0].db_lookup_key]["from"] == home, "missing_outbound")
    for idx, x in enumerate(timed):
        if x.type == "flight":
            f = flights[x.db_lookup_key]
            require(not idx or f["from"] != home, "extra_departure")
            if f["to"] == home:
                require(idx == len(timed)-1, "early_return")
                if x.day != days:
                    require(x.day > 1, "same_day_return")
                    actions.append(["move_return", x.day, days, x.db_lookup_key])
                    visits[x.day].remove(x)
                    x.day = days
                    visits[days].append(x)
    # Do not treat accommodation as a free visit to an unrelated city.
    city = home
    for day in range(1, days):
        if visits[day]:
            city = verifier.item_location(visits[day][-1], kb)
        if day in hotels:
            require(verifier.item_location(hotels[day], kb) == city, "overnight_city")
        else:
            require(len(options[city]) == 1, "no_unique_previous_hotel")
            key = next(iter(options[city]))
            hotels[day] = schema.PlanItem("", "hotel", day, key, kb["hotels"][key]["price"])
            actions.append(["extend_hotel", day, key])
    last = verifier.item_location(timed[-1], kb)
    added_return = None
    if last != home:
        links = [key for key, f in flights.items() if (f["from"], f["to"]) == (last, home)]
        require(len(links) == 1, "no_unique_return")
        key = links[0]
        added_return = schema.PlanItem("", "flight", days, key, flights[key]["price"])
        visits[days].append(added_return)
        actions.append(["complete_return", days, key])
    # Backward upper bounds permit a same-day return without crossing midnight.
    # Never move an event to another day except a terminal early return above.
    latest = {}
    for day, events in visits.items():
        following = None
        for x in reversed(events):
            end_bound = 1439
            if following and (not preserve_time_error or following is added_return):
                end_bound = latest[id(following)] - transit(kb, verifier.item_location(x, kb), following)
            if x.type == "flight":
                dur = flights[x.db_lookup_key]["duration"]
            else:
                require(x.start_time and x.end_time, "missing_visit_time")
                dur = verifier._minutes(x.end_time) - verifier._minutes(x.start_time)
            require(dur > 0, "nonpositive_duration")
            latest[id(x)] = end_bound-dur
            require(latest[id(x)] >= 0, "cross_midnight")
            following = x
    result = []
    prev_city, prev_end = home, None
    for day in range(1, days+1):
        for x in visits[day]:
            dest = verifier.item_location(x, kb)
            start, end = verifier._minutes(x.start_time), verifier._minutes(x.end_time)
            if x.type == "flight":
                duration = flights[x.db_lookup_key]["duration"]
                if start is None:
                    if end is not None:
                        start = end-duration
                        require(start >= 0, "cross_midnight")
                    else:
                        require(x is added_return, "no_departure_anchor")
                        # Planning convention only, never a claimed observation or booking.
                        start = 7*60
            else:
                require(start is not None and end is not None, "missing_visit_time")
                duration = end-start
            require(duration > 0, "nonpositive_duration")
            if not preserve_time_error or x is added_return:
                start = min(start, latest[id(x)])
                if prev_end is not None:
                    start = max(start, prev_end + transit(kb, prev_city, x) - day*1440)
            require(start <= latest[id(x)], "cross_midnight")
            new_start, new_end = clock(start), clock(start+duration)
            if (new_start, new_end) != (x.start_time, x.end_time):
                actions.append(["schedule", day, x.db_lookup_key, x.start_time, x.end_time,
                                new_start, new_end])
            x.start_time, x.end_time = new_start, new_end
            prev_city, prev_end = dest, day*1440 + start + duration
            result.append(x)
        if day < days:
            result.append(hotels[day])
    fixed = review.fixed_fields(replace(plan, items=result), kb, True)
    require(not review.itinerary(fixed, inst, allow_time_violation=preserve_time_error), "itinerary")
    require(real_visits(fixed, inst), "airport_only_coverage")
    return fixed, actions


def real_visits(plan, inst):
    kb = inst["kb"]
    stops = {verifier.item_location(x, kb) for x in plan.items if x.type != "flight"} - {kb["home"]}
    # A deliberate pace negative may have fewer stops. It must not rely on an
    # airport-only visit to obtain a smaller deficit under the paper verifier.
    return len(stops) >= min(len(plan.destinations_visited), inst["profile"]["eta"])


def transit(kb, city, event):
    dest = verifier.item_location(event, kb)
    origin = kb["flights"][event.db_lookup_key]["from"] if event.type == "flight" else dest
    return max(kb["travel_time"][f"{city}|{v}"] for v in (origin, dest))


def product_sets(plan, kb):
    """Nonempty subsets only. Never add a product to obtain a new label."""
    require(len(plan.items) <= 12, "large_basket")
    for n in range(1, len(plan.items)+1):
        for items in combinations(plan.items, n):
            keys = {x.db_lookup_key for x in items}
            if len(keys) == n:
                yield review.fixed_fields(replace(plan, items=list(items)), kb, False)


def categories(plan, kb):
    return Counter(kb["products"][x.db_lookup_key]["category"] for x in plan.items)


def basket(plan, inst, *, match=None, failures=None, headset=False):
    kb, profile = inst["kb"], inst["profile"]
    # On the positive side each retained product must contribute a feature.
    # A minimal-cardinality covering subset satisfies this automatically.
    candidates = []
    for sub in product_sets(plan, kb):
        if match is None and candidates and len(sub.items) > len(candidates[0][1].items):
            break
        if headset and categories(sub, kb) != {"headset": 1}:
            continue
        if match is not None and categories(sub, kb) != categories(match, kb):
            continue
        v = retail.verify_retail(sub, profile, kb)
        if match is None:
            if not v.feasible:
                continue
            rank = (-retail.soft_score(sub, inst["prefs"], kb), v.true_cost)
        else:
            if v.feasible or v.delta_v <= 0 or v.hard != failures:
                continue
            rank = (review.edit_profile(match, sub)["entities"], v.delta_v)
        candidates.append((rank, sub))
    require(candidates, "no_valid_product_subset" if match is None else "negative_no_longer_valid")
    selected = min(candidates, key=lambda e: e[0])[1]
    removed = Counter(x.db_lookup_key for x in plan.items) - Counter(x.db_lookup_key for x in selected.items)
    return selected, [["drop_product", k] for k in sorted(removed.elements())]


def query_flags(pair, chosen):
    """Conservative secondary review, not a substitution of a different user request."""
    q = pair["query"].casefold()
    flags = review.query_risks(q, pair["domain"])
    if re.search(r"<\|.*?\|>|</?(?:think|plan|rationale)>", q):
        flags.add("control_token")
    if pair["domain"] == "travel":
        if re.search(r"\b(spring|summer|fall|autumn|winter|weekend|holiday)\b", q):
            flags.add("query.season_or_weekend")
        return flags
    if re.search(r"\b(device|item|model|product|headset|headphones)\b", q) and len(chosen.items) > 1:
        flags.add("query.single_product")
    if re.search(r"(?:trip to|compatib\w* with|brands? (?:like|such as)|brands? i trust|"
                 r"immersive experiences|(?:in|near) the).{0,50}(?:storewest|marketnorth|shopriver)"
                 r"|(?:aster|birch|cobalt|dune) (?:or|and) (?:storewest|marketnorth|shopriver)"
                 r"|(?:storewest|marketnorth|shopriver) (?:area|brands?)", q):
        flags.add("query.retailer_role")
    if re.search(r"return on investment|natural materials|duplex (?:setup|capabilit)|"
                 r"(?:birch|aster|dune|cobalt)[- ]inspired|(?:storewest|marketnorth|shopriver) style|"
                 r"variety of colou?r|colou?r options|vibrant colou?r|in cobalt\b", q):
        flags.add("query.feature_meaning")
    return flags


def review_request(t):
    """Suggest wording for human review only. Never use a plan/label to construct the text."""
    if t["domain"] != "retail":
        return None
    brand, seller = t["prefs"]
    if brand not in retail.BRANDS or seller not in retail.RETAILERS:
        raise ValueError("Unknown brand or retailer")
    # Resolve a narrow category confusion without treating every other intent
    # mismatch as a correctable typo. The original query is retained verbatim.
    phrase = f"brands like {brand} or {seller}"
    if phrase in t["query"]:
        return dict(basis="role_clarification",
                    text=t["query"].replace(phrase, f"the brand {brand} or the retailer {seller}"))
    features = ", ".join(t["profile"]["required_features"])
    return dict(basis="profile_only_alternative",
                text=f"Please recommend compatible products covering these features: {features}. "
                     f"Stay within my budget and avoid unnecessary extras. I prefer the {brand} "
                     f"brand or shopping at {seller}.")


def score(plan, inst, domain):
    kb, profile = inst["kb"], inst["profile"]
    travel = domain == "travel"
    verify = verifier.verify_travel if travel else retail.verify_retail
    soft = verifier.soft_score if travel else retail.soft_score
    v = verify(plan, profile, kb)
    if travel:
        strict = verify(plan, profile, kb, validation="robustness")
        require(strict.hard == v.hard, "robustness_disagreement")
    norm = verify(plan, profile, kb, severity_mode="normalized")
    return dict(text=plan.render(), verdict=v.to_json(), soft=soft(plan, inst["prefs"], kb)), norm.delta_v


def propose(row, tok):
    src = row["pair"]
    d = src["domain"]
    inst = review.world(d, src["seed"])
    log = dict(id=src["id"], seed=src["seed"], domain=d, actions={}, flags=[], pair_error=None)
    p = deepcopy(src)
    plans = {k: review.parse(src[k]["text"], d) for k in review.SIDES}
    chosen = target = None
    log["original_delta_v"] = src["delta_v"]
    log["original_soft"] = [src[k]["soft"] for k in review.SIDES]
    for side in review.SIDES:
        win = side == "chosen"
        original = src[side]["verdict"]
        try:
            if d == "travel":
                plan, actions = reconcile_route(
                    plans[side], inst, preserve_time_error=not original["hard"]["time"])
            else:
                plan, actions = basket(
                    plans[side], inst, match=chosen, failures=original["hard"],
                    headset=bool(re.search(r"\b(?:headphones|headset)\b", src["query"], re.I)))
            log["actions"][side] = actions
            result, norm = score(plan, inst, d)
            verdict = result["verdict"]
            require(verdict["hard"] == original["hard"] and verdict["feasible"] == win,
                    "hard_signature_changed")
            p[side] = result
            if win:
                chosen = plan
                log["flags"] = sorted(query_flags(src, chosen))
                target = dict(row["sft"], target=chosen.render(),
                              target_with_trace=review.summary_trace(chosen, inst),
                              trace_source="derived_kb_summary_v1", repair_protocol=PROTOCOL)
            else:
                require(verdict["delta_v"] > 0 and norm > 0, "unmeasurable_negative")
                p.update(delta_v=verdict["delta_v"], delta_v_norm=norm)
                require(not review.verify_pair(p, inst, [chosen, plan]), "pair_validation")
        except Unresolved as err:
            log["pair_error"] = f"{side}.{err}"
            if win:
                return log, None, None
            # Never retain a newly valid rejected plan for DPO.
            break
    p["repair_protocol"] = PROTOCOL
    p["edit_kind"] = "reconciled"
    lengths = review.lengths(p, target, tok)
    log["lengths"] = lengths
    if max(lengths[0], lengths[2]) > review.LIMIT:
        log["pair_error"] = "positive_overlength"
        return log, None, None
    if lengths[1] > review.LIMIT:
        log["pair_error"] = "negative_overlength"
    if log["pair_error"]:
        return log, None, target
    log.update(new_delta_v=p["delta_v"], new_soft=[p[s]["soft"] for s in review.SIDES],
               edits=review.edit_profile(chosen, plan))
    log["same_scores"] = (src["delta_v"] == p["delta_v"] and src["delta_v_norm"] == p["delta_v_norm"]
                          and all(src[s]["soft"] == p[s]["soft"] for s in review.SIDES))
    return log, p, target


def source_rows(folder, tok):
    """Pin replay inputs, including completed prefix boundaries, against the prior audit."""
    source, result = folder/"source", folder/"result"
    report = review.read(result/"report.json")
    run = review.identity(source)
    if (report["protocol"] != "local4060_derived_review_v1" or report["source"] != run
            or not report["audit_ok"] or report["production"] is not False):
        raise ValueError("Expected a successful offline v1 review")
    deps = [Path(review.__file__), Path("data/processed/rtx5090_v1/cmdpo/eval.jsonl")]
    if (report["dependencies"] != fingerprint_files(deps)
            or report["source_files"] != fingerprint_files(
                [source/"experiment.identity.json", *sorted(source.glob("*.progress.json"))])
            or report["evidence"] != fingerprint_files(
                [result/"review.jsonl", result/"quarantine.jsonl", result/"raw_sha256.json",
                 result/"strict/audit.json"])):
        raise ValueError("Review identity changed")
    hashes = review.read(result/"raw_sha256.json")
    ledger = data.read_jsonl(result/"review.jsonl")
    accepted = []
    for domain in review.stream.QUOTAS:
        progress = review.read(source/f"{domain}.progress.json")
        reasons = Counter()
        for i in range(progress["world_trials"]):
            path = source/"raw"/domain/f"{i:07d}.json"
            buf = path.read_bytes()
            if hashlib.sha256(buf).hexdigest() != hashes.pop(path.relative_to(source).as_posix()):
                raise ValueError("Source snapshot mismatch")
            row = review.stream.replay(json.loads(buf), domain, run["world_seed"]+i,
                                       review.ReplayOnly())
            status = review.stream.eligible(row, tok)
            reasons[status] += 1
            if status == "accepted":
                accepted.append(row)
        if reasons != Counter(progress["reasons"]) or reasons["accepted"] != progress["retained"]:
            raise ValueError("Frozen counters disagree")
    if hashes or [r["pair"]["id"] for r in accepted] != [r["id"] for r in ledger]:
        raise ValueError("Review and source do not describe the same records")
    return accepted, ledger


def audit_winner(t, inst, tok):
    d = t["domain"]
    plan = review.parse(t["target"], d)
    result, _ = score(plan, inst, d)
    if not result["verdict"]["feasible"] or plan != review.fixed_fields(
            plan, inst["kb"], d == "travel", flight_times=True):
        raise ValueError("Invalid corrected winner")
    if d == "travel":
        if review.itinerary(plan, inst) or not real_visits(plan, inst):
            raise ValueError("Invalid corrected itinerary")
    else:
        # Independent check: dropping any single positive item must break feature coverage.
        required = set(inst["profile"]["required_features"])
        features = [set(inst["kb"]["products"][x.db_lookup_key]["features"]) for x in plan.items]
        for i in range(len(features)):
            if required <= set().union(*features[:i], *features[i+1:]):
                raise ValueError("Redundant product in repaired winner")
    answer = t["target_with_trace"]
    n = len(data.prompt_ids(tok, t["system_prompt"], t["query"])) + len(
        tok.encode(answer, add_special_tokens=False)) + 1
    if answer != review.summary_trace(plan, inst) or n > review.LIMIT:
        raise ValueError("SFT mismatch or truncation")
    return query_flags(t, plan)


def repair(folder, out, tok):
    raw, baseline = source_rows(folder, tok)
    held = list(review.eval_rows(32000000))
    other = data.read_jsonl(Path("data/processed/rtx5090_v1/cmdpo/eval.jsonl"))
    if len(held) != 320 or len(other) != 320:
        raise ValueError("Unexpected evaluation split")
    blocked = set().union(*(review.signatures(x) for x in held+other))
    records = []
    for row, original in zip(raw, baseline, strict=True):
        log, p, t = propose(row, tok)
        log.update(v1_pass=not original["after"], source_before=original["before"])
        records.append((log, p, t))
    # Prefer a usable pair over a standalone winner when two requests coincide.
    seen = set()
    groups = defaultdict(list)
    for log, p, t in sorted(records, key=lambda triple: (bool(triple[0]["flags"]), triple[1] is None)):
        if t is None:
            log["status"] = "quarantine"
            continue
        keys = review.signatures(t)
        if keys & blocked or keys & seen:
            log["status"] = "overlap"
            log["overlap"] = sorted({k for k, *_ in keys & (blocked | seen)})
            continue
        if log["flags"]:
            log["status"] = "request_review"
        else:
            seen.update(keys)
            log["status"] = "pairs" if p else "winner_only"
        groups[log["status"]].append((p, t))
    out.mkdir(parents=True, exist_ok=False)
    proposed = out/"derived"
    proposed.mkdir()
    data.write_jsonl(proposed/"eval.jsonl", held)
    data.write_jsonl(proposed/"pairs.jsonl", [p for p, _ in groups["pairs"]])
    data.write_jsonl(proposed/"sft.jsonl", [t for _, t in groups["pairs"]])
    data.write_jsonl(out/"winner_only.jsonl", [t for _, t in groups["winner_only"]])
    data.write_jsonl(out/"request_review.jsonl", [
        dict(pair=p, winner=t, suggestion=review_request(t)) for p, t in groups["request_review"]])
    data.write_jsonl(out/"ledger.jsonl", [rec for rec, _, _ in records])
    # Re-read the serialized files. Audit both the automatic subset and pending suggestions.
    source_by_id = {r["sft"]["id"]:r for r in raw}
    pairs = data.read_jsonl(proposed/"pairs.jsonl")
    targets = data.read_jsonl(proposed/"sft.jsonl")
    candidates = [dict(pair=p, winner=t) for p, t in zip(pairs, targets, strict=True)]
    candidates += [dict(pair=None, winner=t) for t in data.read_jsonl(out/"winner_only.jsonl")]
    validated = set()
    for pending, rows in [(False, candidates), (True, data.read_jsonl(out/"request_review.jsonl"))]:
        for entry in rows:
            p, t = entry["pair"], entry["winner"]
            src = source_by_id[t["id"]]
            inst = review.world(t["domain"], t["seed"])
            flags = audit_winner(t, inst, tok)
            if bool(flags) != pending or any(t[k] != src["sft"][k] for k in
                    ("domain", "seed", "profile", "prefs", "query", "system_prompt")):
                raise ValueError("Request or review routing mismatch")
            keys = review.signatures(t)
            if keys & blocked or (not pending and keys & validated):
                raise ValueError("Split overlap")
            if not pending:
                validated.update(keys)
            if p:
                plans = [review.parse(p[k]["text"], t["domain"]) for k in review.SIDES]
                if (p["chosen"]["text"] != t["target"] or review.verify_pair(p, inst, plans)
                        or (t["domain"] == "travel" and not real_visits(plans[1], inst))
                        or (t["domain"] == "retail" and
                            categories(plans[0], inst["kb"]) != categories(plans[1], inst["kb"]))
                        or any(plan != review.fixed_fields(plan, inst["kb"], t["domain"] == "travel",
                                                           flight_times=True) for plan in plans)
                        or p["rejected"]["verdict"]["hard"] != src["pair"]["rejected"]["verdict"]["hard"]
                        or any(p[k] != src["pair"][k] for k in
                               ("id", "domain", "seed", "profile", "prefs", "query", "system_prompt"))
                        or max(review.lengths(p, t, tok)) > review.LIMIT):
                    raise ValueError("Repaired pair disagrees with evidence")
    audit = review.validate_export(proposed, blocked, tok)
    stats = {}
    for domain in review.stream.QUOTAS:
        logs = [x for x, _, _ in records if x["domain"] == domain]
        stats[domain] = dict(n=len(logs), v1=sum(x["v1_pass"] for x in logs),
                             status=dict(Counter(x["status"] for x in logs)),
                             pending_pairs=sum(x["status"]=="request_review" and not x["pair_error"]
                                               for x in logs),
                             same_scores=sum(x["status"]=="pairs" and x["same_scores"] for x in logs),
                             reasons=dict(Counter(x["pair_error"] for x in logs if x["pair_error"])),
                             actions=dict(Counter(a[0] for x in logs if x["status"] in ("pairs","winner_only")
                                                  for a in x["actions"]["chosen"])))
        print(domain, stats[domain])
    report = dict(protocol=PROTOCOL, production=False, source=folder.as_posix(), domains=stats,
                  pairs=audit["pairs"], sft=audit["sft"], winner_only=len(groups["winner_only"]),
                  evidence=fingerprint_files([Path(__file__), folder/"result/report.json"]),
                  sha256={f.relative_to(out).as_posix(): hashlib.sha256(f.read_bytes()).hexdigest()
                          for f in sorted(out.rglob("*")) if f.is_file()})
    review.save(out/"report.json", report)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--review", required=True)
    ap.add_argument("--label", required=True)
    args = ap.parse_args()
    for arg in (args.review, args.label):
        if not re.fullmatch("[a-zA-Z0-9_-]+", arg):
            ap.error("Expected a single label")
    out = OUTPUT/args.label
    if out.exists():
        ap.error("Choose a fresh output label")
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(review.stream.TOK, local_files_only=True)
    repair(review.ROOT/args.review, out, tok)


if __name__ == "__main__":
    main()
