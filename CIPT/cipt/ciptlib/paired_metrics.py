"""Offline proposal Eq.3–4 diagnostics. Gold labels never feed proposal or selection."""
from collections import Counter
from .pairs import load_world
from .world import feasible


def paired_decisions(records, rows, form):
    """One observation per world. Count all failures, including compilation abstentions."""
    if form not in ("explicit", "implicit"):
        raise ValueError(form)
    by_id = {r["id"]:r for r in records}
    selected = [row for row in rows if row["form"] == form]
    table = {(r["id"],r["which"]):r for r in selected}
    if len(records) != len(by_id) or len(selected) != len(table) or set(table) != {
            (gid, k) for gid in by_id for k in ("0","1")}:
        raise ValueError("Expected exactly two decisions per world")
    result = {}
    for gid,r in by_id.items():
        sides = [table[gid,k] for k in ("0","1")]
        world = load_world(r)
        passes = []
        for i,row in enumerate(sides):
            ok = row["accepted"] and feasible(world,row["workflow"],r[f"c_{i}"])
            if ok != row["success"]:
                raise ValueError("Gold success mismatch")
            if ok and row["edit_cost"] < r[("d_a","d_b")[i]]:
                raise ValueError("Candidate outside the certified minimum-cost pool")
            passes.append(ok)
        both = all(passes)
        minimal = both and all(x["edit_cost"] == r[k] for x,k in zip(sides,("d_a","d_b")))
        switch = both and sides[0]["workflow"] != sides[1]["workflow"]
        # A repair that also works in C0 is not evidence of a necessary change.
        reversal = switch and not feasible(world,sides[0]["workflow"],r["c_1"])
        if r["reversal"] == "necessity":
            reversal = reversal and feasible(world,sides[1]["workflow"],r["c_0"]) and sides[0]["edit_cost"] < sides[1]["edit_cost"]
        elif r["reversal"] == "strict_feasibility":
            reversal = reversal and not feasible(world,sides[1]["workflow"],r["c_0"])
        else:
            raise ValueError("Missing reversal type")
        result[gid] = dict(pool=r["reversal"], both=both, changed=switch, minimum=bool(minimal),
                           reversal=bool(reversal), minimum_reversal=bool(minimal and reversal),
                           unsafe=any(x["accepted"] and not x["success"] for x in sides))
    return result


def compare_worlds(reference, candidate):
    """Paired differences, with exact two-sided discordance test per split, no pooling."""
    if reference.keys() != candidate.keys() or any(reference[k]["pool"] != candidate[k]["pool"] for k in reference):
        raise ValueError("Mismatched world sets or reversal strata")
    out = {}
    for pool in ("all","strict_feasibility","necessity"):
        ids = [k for k,r in reference.items() if pool == "all" or r["pool"] == pool]
        if not ids:
            continue
        detail = {"worlds":len(ids)}
        for metric in ("both","minimum","changed","reversal","minimum_reversal","unsafe"):
            counts = Counter((int(reference[k][metric]),int(candidate[k][metric])) for k in ids)
            plus,minus = counts[0,1],counts[1,0]
            n = plus+minus
            # Integer recurrence avoids repeated large binomial evaluations.
            cumulative, term = 1,1
            for i in range(1,min(plus,minus)+1):
                term = term*(n-i+1)//i
                cumulative += term
            detail[metric] = {"both_true":counts[1,1],"both_false":counts[0,0],
                "reference_only":minus, "candidate_only":plus, "delta":(plus-minus)/len(ids),
                "exact_p_unadjusted":min(1.,(2*cumulative)/(1<<n))}
        out[pool] = detail
    return out


def edit_diagnostics(records, rows, form):
    """Score already-decided actions. No ground truth is sent back to decoding."""
    import json
    from .edits import parse_script
    worlds = {r["id"]: r for r in records}
    selected = [r for r in rows if r["form"] == form]
    sides = ("0",) if form == "unconstrained" else ("0", "1")
    if len(selected) != len(worlds)*len(sides) or {(r["id"],r["which"]) for r in selected} != {
            (gid, side) for gid in worlds for side in sides}:
        raise ValueError("Incomplete edit diagnostic input")
    required = repaired = unchanged = preserved = overedit = optimal = 0
    actions = Counter()
    for row in selected:
        rec = worlds[row["id"]]
        best = 0 if form == "unconstrained" else rec["d_a" if row["which"]=="0" else "d_b"]
        ok = row["success"]
        if best:
            required += 1
            repaired += int(ok)
        else:
            unchanged += 1
            preserved += int(ok and row["edit_cost"] == 0)
            overedit += int(ok and row["edit_cost"] > 0)
        optimal += int(ok and row["edit_cost"] == best)
        if row.get("generated"):
            try:
                action = json.dumps(parse_script(row["generated"][0]), sort_keys=True)
            except ValueError:
                action = "<invalid>"
            actions[action] += 1
    result = dict(required=required, repaired=repaired, unchanged_allowed=unchanged,
                  preserved=preserved, unnecessary_edits=overedit, minimum_cost_success=optimal,
                  top1_generated=sum(actions.values()), distinct_top1=len(actions),
                  constant_top1=sum(actions.values()) > 1 and len(actions) == 1)
    if form != "unconstrained":
        paired = paired_decisions(records, rows, form)
        result.update(worlds=len(paired), minimum_reversal=sum(r["minimum_reversal"] for r in paired.values()))
    return result
