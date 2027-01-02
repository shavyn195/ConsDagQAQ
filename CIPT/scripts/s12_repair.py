"""S12. Match the marginal transit cue within each (minimum cities, days) group."""

from collections import Counter, defaultdict
from dataclasses import replace
import json
from s10_repair import (
    check,
    verified,
    rev,
    stable,
    verifier,
    amounts,
    retail_review,
    verdict,
    timed,
)
from s10_controls import lengths, flights
from s11_routes import change, transfer_ok, mismatches
from s11_repair import OUT as PARENT, REPORT as PREVIOUS, control_panel
from s11_extract import PIN as MANIFEST

GEN = "dual_qwen_s12_transit_balanced_1600"
OUT = PARENT.with_name("rtmed_s12_1600")
REPORT = PREVIOUS.with_name("s12")
# Remove attributes the product catalogue cannot verify, not the stated features.
EDITS = {
    32023448: ("a reliable pair of headphones", "a pair of headphones"),
    32100734: (" that works well in a compact setup", ""),
    32300519: (
        "I need a noise-cancelling headset for daily use with good sound quality and comfortable fit. I’d prefer a model from Dune, and I’m looking for something that works well with my current devices without needing extra setup. I want to buy it from StoreWest.",
        "I need a noise-cancelling headset for daily use within my budget. I'd prefer a Dune model sold by StoreWest if possible.",
    ),
    32801025: ("a good quality microphone", "a microphone"),
}


def adjust(row):
    q = row["query"]
    if row["domain"] == "retail" and row["seed"] in EDITS:
        a, b = EDITS[row["seed"]]
        check(q.count(a) == 1, "unexpected request")
        return q.replace(a, b)
    return q


def implicit(plan, kb):
    prev = kb["home"]
    for it in plan.items:
        dest = verifier.item_location(it, kb)
        origin = (
            kb["flights"][it.db_lookup_key]["from"] if it.type == "flight" else dest
        )
        if prev != origin:
            return True
        prev = dest
    return False


def swaps(plan, kb, retime):
    used = {x.db_lookup_key for x in plan.items}
    for i, x in enumerate(plan.items):
        if x.type not in ("restaurant", "activity"):
            continue
        table = kb[rev.synthesis.TYPE_TABLE[x.type]]
        for k, ref in table.items():
            if (
                k in used
                or ref["city"] not in plan.destinations_visited
                or ref["city"] == table[x.db_lookup_key]["city"]
            ):
                continue
            y = replace(x, db_lookup_key=k)
            yield change(plan, i, y, kb)
            if not retime:
                continue
            duration = verifier._minutes(x.end_time) - verifier._minutes(x.start_time)
            for j in (i - 1, i + 1):
                if not 0 <= j < len(plan.items):
                    continue
                z = plan.items[j]
                if z.day != x.day or not z.start_time:
                    continue
                city = verifier.item_location(z, kb)
                if j > i and z.type == "flight":
                    city = kb["flights"][z.db_lookup_key]["from"]
                a, b = (city, ref["city"]) if j < i else (ref["city"], city)
                gap = kb["travel_time"][a + "|" + b]
                if gap < 20:
                    continue
                start = (
                    verifier._minutes(z.end_time) + gap - 15
                    if j < i
                    else verifier._minutes(z.start_time) - gap + 15 - duration
                )
                if 420 <= start <= 1290 - duration:
                    yield change(plan, i, timed(y, start), kb)


def option(row, w, l, inst, tok):
    kb = inst["kb"]
    old = verdict(l, inst)
    time = not old.hard["time"]
    choices = {}
    for source in (w, l) if time else (l,):
        for obj in swaps(source, kb, time and source is w):
            v = verdict(obj, inst)
            if v.hard != old.hard or not implicit(obj, kb):
                continue
            if not time and not transfer_ok(obj, kb):
                continue
            if time and transfer_ok(obj, kb):
                continue
            if rev.itinerary(obj, inst, allow_time_violation=time):
                continue
            ordered = [(x.day, x.start_time) for x in obj.items if x.start_time]
            if ordered != sorted(ordered):
                continue
            choices[obj.render()] = obj
    if not choices:
        return None
    size, *sizes = lengths(tok, [w.render(), *choices])
    best = []
    for obj, n in zip(choices.values(), sizes, strict=True):
        if n != size:
            continue
        v = verdict(obj, inst)
        rank = (
            mismatches(w, obj),
            abs(v.delta_v - old.delta_v),
            mismatches(l, obj),
            stable(obj.render()),
        )
        best.append((rank, obj))
    return min(best, key=lambda x: x[0]) if best else None


def group(row):
    return row["profile"]["eta"], row["profile"]["days"]


def rebalance(rows, tok):
    deficits = Counter()
    groups = defaultdict(list)
    for r in rows:
        if r["domain"] != "travel":
            continue
        inst = rev.world("travel", r["seed"])
        w, l = [rev.parse(r[s]["text"], "travel") for s in rev.SIDES]
        a, b = [implicit(x, inst["kb"]) for x in (w, l)]
        g = group(r)
        deficits[g] += int(a) - int(b)
        if b:
            continue
        if a or not r["rejected"]["verdict"]["hard"]["time"]:
            groups[g].append((not a, stable(r["id"]), r))
    log = {}
    for g, n in sorted(deficits.items()):
        check(n >= 0, "unexpected direction")
        for other, _, r in sorted(groups[g]):
            if n == 0:
                break
            inst = rev.world("travel", r["seed"])
            w, l = [rev.parse(r[s]["text"], "travel") for s in rev.SIDES]
            opt = option(r, w, l, inst, tok)
            if not opt:
                continue
            rank, obj = opt
            v = verdict(obj, inst)
            kb = inst["kb"]
            r.update(
                rejected=dict(
                    text=obj.render(),
                    soft=verifier.soft_score(obj, r["prefs"], kb),
                    verdict=v.to_json(),
                ),
                delta_v=v.delta_v,
                delta_v_norm=verifier.verify_travel(
                    obj, r["profile"], kb, severity_mode="normalized"
                ).delta_v,
                repair_protocol="s12_matched_transfer_v1",
                edit_kind="s12_" + ("time" if other else "pace"),
            )
            log[r["id"]] = dict(kind="time" if other else "pace", distance=rank[0])
            n -= 1
        print(
            "Stratum", g, "original imbalance", deficits[g], "remaining", n, flush=True
        )
        check(n == 0, "insufficient matches " + str(g))
    return log


def audit(pairs, before, sft):
    net = Counter()
    details = []
    for r, p, t in zip(pairs, before, sft, strict=True):
        d = r["domain"]
        k = r["id"]
        check(
            all(
                r[key] == p[key]
                for key in (
                    "id",
                    "domain",
                    "seed",
                    "chosen",
                    "profile",
                    "prefs",
                    "system_prompt",
                )
            ),
            k,
        )
        check(
            t["seed"] == r["seed"]
            and t["domain"] == d
            and r["query"] == t["query"] == adjust(p),
            k,
        )
        check(r["rejected"]["verdict"]["hard"] == p["rejected"]["verdict"]["hard"], k)
        inst = rev.world(d, r["seed"])
        w, l = [rev.parse(r[s]["text"], d) for s in rev.SIDES]
        check(
            t["target"] == w.render()
            and t["target_with_trace"] == rev.summary_trace(w, inst),
            k,
        )
        check(not rev.verify_pair(r, inst, (w, l)) and not amounts(r)[0], k)
        flags = None
        if d == "travel":
            check(flights(w) == flights(l) and len(w.items) == len(l.items), k)
            flags = [implicit(x, inst["kb"]) for x in (w, l)]
            net[group(p)] += int(flags[0]) - int(flags[1])
        else:
            check(r["rejected"] == p["rejected"] and retail_review(r) == ([], None), k)
        changed = [s for s in ("query", "rejected") if r[s] != p[s]]
        details.append(
            dict(
                id=k,
                implicit=flags,
                changed=changed,
                before=stable(json.dumps(p, sort_keys=True)),
                after=stable(json.dumps(r, sort_keys=True)),
            )
        )
    check(len(net) == 4 and not any(net.values()), "residual directional bias")
    return details


def original():
    m = json.loads(verified(PARENT / "manifest.json", MANIFEST))
    return tuple(
        [json.loads(line) for line in verified(PARENT / n, m["sha256"][n]).splitlines()]
        for n in ("pairs.jsonl", "sft.jsonl", "eval.jsonl")
    )


def build(model):
    from transformers import AutoTokenizer
    from copy import deepcopy

    tok = AutoTokenizer.from_pretrained(model, local_files_only=True)
    pairs, sft, held = original()
    before = deepcopy(pairs)
    log = rebalance(pairs, tok)
    for r, t in zip(pairs, sft, strict=True):
        q = adjust(r)
        if q != r["query"]:
            for obj in (r, t):
                obj.update(
                    query=q,
                    query_source="s12_catalog_scope",
                    repair_protocol="s12_catalog_v1",
                )
    q = {r["query"].casefold() for r in pairs}
    check(
        len(q) == 1600 and not q.intersection(r["query"].casefold() for r in held),
        "overlap",
    )
    details = audit(pairs, before, sft)
    for c in details:
        c.update(log.get(c["id"], {}))
    print(Counter((c.get("kind"), c.get("distance")) for c in details), flush=True)
    return pairs, sft, held, details
