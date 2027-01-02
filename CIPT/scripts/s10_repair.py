"""Deterministic, train-only S10 repairs. No outputs, scores or model calls."""

from collections import Counter
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from itertools import combinations, product
import json
import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path("cmd-dpo/scripts").resolve()))
import review4060 as rev
from cmdpo import schema, retail, verifier
from s9_preference_audit import DATA as PARENT, MANIFEST, verified, check, cents
import s9_preference_audit as candidates
from s7_dataset_report import retail_review, amounts
from rtmed_s7_quality import weekday_conflict

GEN = "dual_qwen_s10_preference_matched_1600"
OUT = PARENT.with_name("rtmed_s10c_1600")
REPORT = Path("runs/local4060/dual_v1/s10c")
MIC = {32800412, 32800592, 32800929}
# Inspection of training wording only. Include requests with and without brand matches.
CLARIFY = set(
    map(
        int,
        """
32022167 32023908 32023933 32026075 32100455 32100845 32300457 32300685
32500028 32500127 32500165 32500283 32500389 32500468 32500521 32500538 32500598
32500697 32500734 32500816 32500989 32500995 32501065 32501067 32501213
32501217 32501218 32501257 32501289 32501321 32501331 32501341 32600029 32600369
32600395 32600722 32600729 32600780 32600900 32600921 32600923 32601172
32700394 32800445 32800476 32801560
""".split(),
    )
)
FLEX = (
    "My brand and store choices are flexible.",
    "Other brands and shops are fine if needed.",
    "The brand and retailer are preferences, not requirements.",
    "If needed, I can be flexible about both the brand and where I shop.",
)


def stable(key):
    return sha256(str(key).encode()).hexdigest()


WIRELESS = (
    "Any item in the bundle can provide the wireless connection.",
    "For wireless access, any one of the products will do.",
    "I don't mind which item provides wireless connectivity.",
    "At least one item must support wireless access, but it can be any of them.",
)


def clarify_bundle(q, features):
    """Decide from the request and required features alone, before seeing the plans."""
    if len(features) < 2 or "wireless" not in features:
        return False
    q = q.casefold()
    if not re.search(r"\bwireless (?:connectivity|access)\b", q):
        return False
    return not re.search(
        r"\b(?:has|supports?|offers?|features?|includes?|provides?|having) wireless "
        r"|(?<!setup )(?<!options )(?<!bundle )with wireless "
        r"|wireless (?:connectivity|access) (?:on|for|with|in|to) (?:my |a |the )?(?:printer|headset|console|microphone|audio)"
        r"|(?:headset|audio gear|printer|device) with [^.!?,]* and wireless "
        r"|separate product|another item",
        q,
    )


def improve(p, inst, w):
    """Keep all original attributes, device bindings, brand/store hits and cost ceiling."""
    kb = inst["kb"]
    if p["domain"] == "retail":
        db = json.JSONDecoder().raw_decode(
            p["system_prompt"].split("=== GROUND TRUTH DATABASE ===")[1].lstrip()
        )[0]
        item = candidates.retail(p, db, candidates.plan(p, "chosen")["items"]).get(
            "preserve_hits"
        )
        return retail.plan_for(item["keys"], kb) if item else w
    current = deepcopy(w)
    while True:
        view = dict(
            p,
            chosen=dict(
                text=current.render(), soft=verifier.soft_score(current, p["prefs"], kb)
            ),
        )
        swap = candidates.travel(
            view, kb, candidates.plan(view, "chosen")["items"]
        ).get("swap")
        if not swap:
            return current
        current.items[swap["index"]].db_lookup_key = swap["key"]
        current = rev.fixed_fields(current, kb, True)


def clock(m):
    return f"{m//60:02d}:{m%60:02d}"


def timed(it, start):
    duration = verifier._minutes(it.end_time) - verifier._minutes(it.start_time)
    return replace(it, start_time=clock(start), end_time=clock(start + duration))


def verdict(plan, inst):
    return verifier.verify_travel(plan, inst["profile"], inst["kb"])


def violation(v):
    return sorted(k for k, b in v.hard.items() if not b)


def available(l, inst):
    """Find same-city gaps between existing events. Never invent destinations or padding."""
    kb = inst["kb"]
    used = {i.db_lookup_key for i in l.items}
    prev = kb["home"]
    end = 0
    for pos, x in enumerate(l.items):
        city = verifier.item_location(x, kb)
        start = (x.day - 1) * 1440
        if x.type == "hotel":
            if prev == city and end <= start:
                yield from visits(kb, used, city, pos, x.day, 8 * 60, 21 * 60)
            prev = city
            end = x.day * 1440
            continue
        origin = kb["flights"][x.db_lookup_key]["from"] if x.type == "flight" else city
        if prev == origin and origin != kb["home"]:
            lo = max(8 * 60, end - start + 30)
            hi = verifier._minutes(x.start_time) - 30
            yield from visits(kb, used, origin, pos, x.day, lo, hi)
        prev = city
        end = start + verifier._minutes(x.end_time)
        if pos + 1 < len(l.items) and l.items[pos + 1].type == "hotel":
            hotel = l.items[pos + 1]
            if hotel.day == x.day and city == verifier.item_location(hotel, kb):
                yield from visits(
                    kb, used, city, pos + 1, x.day, end - start + 30, 21 * 60
                )


def visits(kb, used, city, pos, day, lo, hi):
    for kind, slots in (
        ("activity", (9, 10, 11, 13, 14, 15, 16, 17)),
        ("restaurant", (8, 12, 13, 17, 18, 19)),
    ):
        table = rev.synthesis.TYPE_TABLE[kind]
        duration = 90 if kind == "activity" else 60
        for hour in slots:
            if lo <= hour * 60 and hour * 60 + duration <= hi:
                for key, ref in kb[table].items():
                    if ref["city"] == city and key not in used:
                        yield pos, schema.PlanItem(
                            f"{kind.title()} in {city}",
                            kind,
                            day,
                            key,
                            float(ref["price"]),
                            clock(hour * 60),
                            clock(hour * 60 + duration),
                        )


def match_pace(l, inst, n, *, allow_rebook=True):
    """Complete sparse negative schedules without changing the violated constraints."""
    original = verdict(l, inst)
    check(not original.hard["pace"], "unexpected shorter negative")
    by_day = {}
    for pos, it in available(l, inst):
        by_day.setdefault(it.day, []).append((pos, it))
    days = sorted(
        by_day,
        key=lambda day: (sum(i.day == day and i.type != "hotel" for i in l.items), day),
    )
    for day in days:
        # prefer natural gaps on quieter days. Never inspect negative soft scores.
        by_day[day].sort(
            key=lambda z: stable((inst["seed"], z[1].db_lookup_key, z[1].start_time))
        )

    def ranked():
        for group in combinations(days, n):
            yield from product(*(by_day[d] for d in group))
        if n > 1:
            yield from combinations([e for d in days for e in by_day[d]], n)

    for choices in ranked():
        if len({x.db_lookup_key for _, x in choices}) != n:
            continue
        if (
            l.total_stated_cost + sum(x.stated_price for _, x in choices)
            > inst["profile"]["budget"] + 0.001
        ):
            continue
        ordered = sorted(choices, key=lambda z: (z[0], z[1].start_time))
        if any(
            a.day == b.day
            and verifier._minutes(b.start_time) - verifier._minutes(a.end_time) < 30
            for (_, a), (_, b) in zip(ordered, ordered[1:])
        ):
            continue
        tmp = deepcopy(l)
        for pos, it in reversed(ordered):
            tmp.items.insert(pos, it)
        tmp = rev.fixed_fields(tmp, inst["kb"], True)
        if verdict(tmp, inst).hard == original.hard and not rev.itinerary(
            tmp, inst, allow_time_violation=not original.hard["time"]
        ):
            return tmp
    if allow_rebook:
        # A cheaper stay in the same city can fund visits without adding a cost violation.
        kb = inst["kb"]
        for key in dict.fromkeys(i.db_lookup_key for i in l.items if i.type == "hotel"):
            ref = kb["hotels"][key]
            for k, v in sorted(kb["hotels"].items(), key=lambda kv: -kv[1]["price"]):
                if v["city"] != ref["city"] or v["price"] >= ref["price"]:
                    continue
                tmp = deepcopy(l)
                for x in tmp.items:
                    if x.db_lookup_key == key:
                        x.db_lookup_key = k
                tmp = rev.fixed_fields(tmp, kb, True)
                alt = match_pace(tmp, inst, n, allow_rebook=False)
                if (
                    len(alt.items) == len(l.items) + n
                    and verdict(alt, inst).hard == original.hard
                ):
                    return alt
    return l


def match_time(w, l, inst):
    """Prefer a single rescheduled event to a spurious extra leg."""
    old = verdict(l, inst)
    check(not old.hard["time"], "unexpected longer negative")
    kb = inst["kb"]
    base = w
    if not old.hard["cost"]:
        for i, x in enumerate(l.items):
            if (
                x.type in ("activity", "restaurant")
                and len(l.items) == len(w.items) + 1
            ):
                tmp = rev.fixed_fields(
                    replace(l, items=l.items[:i] + l.items[i + 1 :]), kb, True
                )
                if verdict(tmp, inst).hard == old.hard and not rev.itinerary(
                    tmp, inst, allow_time_violation=True
                ):
                    return tmp
        candidates = []
        for i, x in enumerate(w.items):
            if x.type == "flight":
                continue
            table = kb[rev.synthesis.TYPE_TABLE[x.type]]
            for k, v in table.items():
                if v["city"] == table[x.db_lookup_key]["city"] and not any(
                    y.db_lookup_key == k for y in w.items
                ):
                    a = deepcopy(w)
                    a.items[i].db_lookup_key = k
                    a = rev.fixed_fields(a, kb, True)
                    cost = verdict(a, inst).raw_severity["cost"]
                    if cost > 0:
                        candidates.append((abs(cost - old.raw_severity["cost"]), a))
        if not candidates:
            return l
        base = min(candidates, key=lambda z: z[0])[1]
    options = []
    for i, x in enumerate(base.items):
        if x.type == "hotel":
            continue
        duration = verifier._minutes(x.end_time) - verifier._minutes(x.start_time)
        for start in range(6 * 60, 24 * 60 - duration, 15):
            tmp = replace(
                base, items=base.items[:i] + [timed(x, start)] + base.items[i + 1 :]
            )
            # Leave emission order chronological; overlap or inadequate transit is the violation.
            times = [y.start_time for y in tmp.items if y.start_time and y.day == x.day]
            if times != sorted(times):
                continue
            v = verdict(tmp, inst)
            if v.hard == old.hard and not rev.itinerary(
                tmp, inst, allow_time_violation=True
            ):
                options.append(
                    (
                        abs(v.raw_severity["time"] - old.raw_severity["time"]),
                        abs(start - verifier._minutes(x.start_time)),
                        tmp,
                    )
                )
    return min(options, key=lambda z: z[:2])[2] if options else l


def retail_negative(w, l, inst):
    """Preserve the old violation types and prefer a single swap close to the draft."""
    kb = inst["kb"]
    keys = [i.db_lookup_key for i in w.items]
    old = {i.db_lookup_key for i in l.items}
    if len(set(keys) - old) == 1:
        return l
    target = retail.verify_retail(l, inst["profile"], kb)
    options = []
    for j, k in enumerate(keys):
        for other, p in kb["products"].items():
            if other in keys or p["category"] != kb["products"][k]["category"]:
                continue
            changed = keys[:j] + [other] + keys[j + 1 :]
            tmp = retail.plan_for(changed, kb)
            v = retail.verify_retail(tmp, inst["profile"], kb)
            if v.hard == target.hard:
                options.append(
                    (len(set(changed) - old), abs(v.delta_v - target.delta_v), tmp)
                )
    return min(options, key=lambda t: t[:2])[-1] if options else l


def rebuild(p, t):
    inst = rev.world(p["domain"], p["seed"])
    kb = inst["kb"]
    travel = p["domain"] == "travel"
    orig, l = [rev.parse(p[key]["text"], p["domain"]) for key in rev.SIDES]
    check(not rev.verify_pair(p, inst, (orig, l)), p["id"])
    check(
        t["query"] == p["query"]
        and orig.render() == t["target"]
        and t["target_with_trace"] == rev.summary_trace(orig, inst),
        "Parent SFT",
    )
    w = improve(p, inst, orig)
    prior = deepcopy(p)
    if not travel:
        clauses = [p["query"].rstrip()]
        if p["seed"] in MIC:
            check(
                "a separate microphone" in clauses[0]
                and "microphone" in p["profile"]["required_features"],
                "mic source drift",
            )
            clauses[0] = clauses[0].replace(
                "a separate microphone", "a headset with a microphone"
            )
        check("separate microphone" not in clauses[0].casefold(), "unclear device")
        if clarify_bundle(p["query"], p["profile"]["required_features"]):
            clauses.append(WIRELESS[int(stable("wifi" + p["id"]), 16) % len(WIRELESS)])
        if p["seed"] in CLARIFY:
            clauses.append(FLEX[int(stable(p["id"]), 16) % len(FLEX)])
        if len(clauses) > 1 or p["seed"] in MIC:
            q = " ".join(clauses)
            for obj in (p, t):
                obj.update(
                    query=q,
                    query_source=(
                        "s10_headset_binding"
                        if p["seed"] in MIC
                        else "s10_bundle_or_optional_preference"
                    ),
                    query_basis="profile_and_optional_prefs",
                )
        l = retail_negative(w, l, inst)
    elif len(w.items) > len(l.items):
        l = match_pace(l, inst, len(w.items) - len(l.items))
    elif len(w.items) < len(l.items):
        l = match_time(w, l, inst)
    verify = verifier.verify_travel if travel else retail.verify_retail
    soft = verifier.soft_score if travel else retail.soft_score
    for side, obj in zip(rev.SIDES, (w, l)):
        v = verify(obj, p["profile"], kb)
        check(v.hard == prior[side]["verdict"]["hard"], "changed violation pattern")
        p[side] = dict(
            text=obj.render(), verdict=v.to_json(), soft=soft(obj, p["prefs"], kb)
        )
    p.update(
        delta_v=v.delta_v,
        delta_v_norm=verify(l, p["profile"], kb, severity_mode="normalized").delta_v,
    )
    change = [key for key in ("query", "chosen", "rejected") if prior[key] != p[key]]
    if change:
        p["repair_protocol"] = t["repair_protocol"] = "s10_preference_matched_v1"
        if "chosen" in change or "rejected" in change:
            p["edit_kind"] = "s10_" + ("_".join(violation(v)))
        t.update(target=w.render(), target_with_trace=rev.summary_trace(w, inst))
    check(
        w.total_stated_cost <= orig.total_stated_cost
        and p["chosen"]["soft"] >= prior["chosen"]["soft"],
        "winner regression",
    )
    check(
        not rev.verify_pair(p, inst, (w, l))
        and not amounts(p)[0]
        and not weekday_conflict(p),
        p["id"],
    )
    if not travel:
        check(retail_review(p) == ([], None), "retail binding")
    return dict(
        id=p["id"],
        changed=change,
        parent_kind=prior["edit_kind"],
        before=stable(json.dumps(prior, sort_keys=True)),
        after=stable(json.dumps(p, sort_keys=True)),
        gap=len(w.items) - len(l.items),
    )


def build():
    manifest = json.loads(verified(PARENT / "manifest.json", MANIFEST))
    pairs, sft, held = (
        [
            json.loads(l)
            for l in verified(PARENT / k, manifest["sha256"][k]).splitlines()
        ]
        for k in ("pairs.jsonl", "sft.jsonl", "eval.jsonl")
    )
    check(len(pairs) == len(sft) == 1600 and len(held) == 320, "parent sizes")
    log = []
    for p, t in zip(pairs, sft, strict=True):
        check((p["domain"], p["seed"]) == (t["domain"], t["seed"]), "wrong SFT")
        log.append(rebuild(p, t))
    check(
        len({x["query"].casefold() for x in pairs}) == 1600
        and not {x["query"].casefold() for x in held}.intersection(
            p["query"].casefold() for p in pairs
        ),
        "request overlap",
    )
    check(
        {p["seed"] for p in pairs if p["query"].endswith(FLEX)} == CLARIFY,
        "clarifications",
    )
    check(
        not any(re.search(r"[.!?][A-Z]", p["query"]) for p in pairs),
        "sentence boundary",
    )
    check(not any(l["gap"] for l in log), "unmatched pair")
    return pairs, sft, held, log


def control_panel(tok, pairs):
    """Exact-match audit stratum only. Never filter the primary set by model outputs."""
    summary = {}
    ids = []
    for d in ("travel", "retail"):
        group = [p for p in pairs if p["domain"] == d]
        counts = Counter()
        for p in group:
            left, right = [rev.parse(p[k]["text"], d) for k in rev.SIDES]
            lengths = [
                len(tok.encode(obj.render(), add_special_tokens=False))
                for obj in (left, right)
            ]
            flights = [
                sum(getattr(it, "type", None) == "flight" for it in obj.items)
                for obj in (left, right)
            ]
            check(len(left.items) == len(right.items), "unmatched counts")
            counts["n"] += 1
            counts["longer"] += int(lengths[0] > lengths[1])
            counts["equal_tokens"] += int(lengths[0] == lengths[1])
            counts["more_flights"] += int(flights[0] > flights[1])
            counts["equal_flights"] += int(flights[0] == flights[1])
            if lengths[0] == lengths[1] and flights[0] == flights[1]:
                ids.append(p["id"])
                counts["matched"] += 1
                counts["matched_soft"] += int(
                    p["chosen"]["soft"] > p["rejected"]["soft"]
                )
                counts[
                    "matched_"
                    + "+".join(
                        sorted(
                            k
                            for k, v in p["rejected"]["verdict"]["hard"].items()
                            if not v
                        )
                    )
                ] += 1
        summary[d] = counts
    return dict(ids=ids, summary=summary)


if __name__ == "__main__":
    pairs, sft, held, log = build()
    print(Counter((x["domain"], k) for x, l in zip(pairs, log) for k in l["changed"]))
    print(Counter(l["gap"] for l in log), [l["id"] for l in log if l["gap"]][:25])
