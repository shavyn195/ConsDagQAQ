"""Candidate itineraries using the same transit matrix as the CM travel task."""

from dataclasses import replace
from itertools import permutations
from s10_repair import rev, verifier, verdict, stable, clock, check, improve
from s10_controls import flights, lengths, one_edit


def transfer_ok(plan, kb):
    # A hotel blocks its night. Require a 22:00 arrival and a 06:00 departure.
    prev, end = kb["home"], 0
    for it in plan.items:
        city = verifier.item_location(it, kb)
        origin = (
            kb["flights"][it.db_lookup_key]["from"] if it.type == "flight" else city
        )
        today = 1440 * (it.day - 1)
        start = today + (verifier._minutes(it.start_time) if it.start_time else 22 * 60)
        if start - end < kb["travel_time"][prev + "|" + origin]:
            return False
        end = today + (verifier._minutes(it.end_time) if it.end_time else 30 * 60)
        prev = city
    return True


def change(plan, i, it, kb):
    return rev.fixed_fields(
        replace(plan, items=plan.items[:i] + [it] + plan.items[i + 1 :]), kb, True
    )


def activity_slots(w, kb):
    """Use an actual free interval for an attraction instead of a connecting flight."""
    used = {it.db_lookup_key for it in w.items}
    for i, it in enumerate(w.items[1:-1], 1):
        if it.type != "flight":
            continue
        leg = kb["flights"][it.db_lookup_key]
        for k, v in kb["activities"].items():
            if v["city"] not in (leg["from"], leg["to"]) or k in used:
                continue
            for h in (10, 14, 16, 9, 11, 13, 15, 17, 18):
                item = replace(
                    it,
                    db_lookup_key=k,
                    type="activity",
                    start_time=clock(h * 60),
                    end_time=clock(h * 60 + 90),
                )
                obj = change(w, i, item, kb)
                if transfer_ok(obj, kb):
                    yield obj
                    break


def excursion(l, kb):
    """One out-and-back day trip. Do not change the arrival or departure airports."""
    for i, it in enumerate(l.items):
        if it.type != "activity":
            continue
        for k, v in kb["activities"].items():
            if v["city"] in l.destinations_visited or v["city"] == kb["home"]:
                continue
            for h in (None, 10, 11, 13, 14, 15, 16):
                x = replace(it, db_lookup_key=k)
                if h:
                    x = replace(
                        x, start_time=clock(h * 60), end_time=clock(h * 60 + 90)
                    )
                obj = change(l, i, x, kb)
                if transfer_ok(obj, kb):
                    yield obj
                    break


def winners(p, w, l, inst):
    kb = inst["kb"]
    for method, source in (
        ("day_trip", excursion(l, kb)),
        ("matrix_transfer", activity_slots(w, kb)),
    ):
        for obj in source:
            if (
                flights(obj) != flights(l)
                or obj.total_stated_cost > w.total_stated_cost
            ):
                continue
            if verifier.soft_score(obj, inst["prefs"], kb) < p["chosen"]["soft"]:
                continue
            if not verdict(obj, inst).feasible or rev.itinerary(obj, inst):
                continue
            yield method, obj


def redirect(plan, mapping, kb):
    """Substitute actual city-specific bookings. Keep dates, times and categories."""
    routes = {(x["from"], x["to"]): k for k, x in kb["flights"].items()}
    items = []
    for x in plan.items:
        table = kb[rev.synthesis.TYPE_TABLE[x.type]]
        ref = table[x.db_lookup_key]
        if x.type == "flight":
            key = routes.get(tuple(mapping.get(ref[a], ref[a]) for a in ("from", "to")))
        else:
            city = mapping.get(ref["city"], ref["city"])
            key = next(
                (
                    k
                    for k, v in table.items()
                    if v["city"] == city
                    and k.rsplit("_", 1)[1] == x.db_lookup_key.rsplit("_", 1)[1]
                ),
                None,
            )
        if key is None:
            return None
        items.append(replace(x, db_lookup_key=key))
    leisure = [
        it.db_lookup_key for it in items if it.type in ("activity", "restaurant")
    ]
    if len(leisure) != len(set(leisure)):
        return None
    return rev.fixed_fields(replace(plan, items=items), kb, True, flight_times=True)


def route_options(p, w, l, inst):
    kb = inst["kb"]
    old = p["rejected"]["verdict"]["hard"]
    # A-B-C becomes A-B-A. No synthetic departure, no early return home.
    if len(w.destinations_visited) == 3 and flights(w) == 4:
        a, b, c = w.destinations_visited
        for mapping in ({c: a}, {a: c}):
            v = redirect(w, mapping, kb)
            if (
                v
                and verdict(v, inst).hard == old
                and transfer_ok(v, kb)
                and not rev.itinerary(v, inst)
            ):
                yield "revisit", w, v
    if not old["time"]:
        return
    targets = sorted({v["city"] for v in kb["activities"].values()})
    losers = [l] if transfer_ok(l, kb) else []
    for dest in permutations(targets, len(l.destinations_visited)):
        if list(dest) == l.destinations_visited:
            continue
        other = redirect(l, dict(zip(l.destinations_visited, dest)), kb)
        if (
            other
            and verdict(other, inst).hard == old
            and transfer_ok(other, kb)
            and not rev.itinerary(other, inst)
        ):
            losers.append(other)
    used = set()
    for method, obj in winners(p, w, l, inst):
        obj = improve(p, inst, obj)
        if obj.render() in used:
            continue
        used.add(obj.render())
        for other in losers:
            if set(other.destinations_visited) <= set(obj.destinations_visited):
                yield method, obj, other


def mismatches(a, b):
    return sum(i != j for i, j in zip(a.items, b.items, strict=True))


def reschedule(w, inst):
    # Sparse calendars can have just one timed event per day. Move one booking
    # into a genuine arrival/departure conflict in the same city.
    kb = inst["kb"]
    for i, x in enumerate(w.items):
        if x.type not in ("restaurant", "activity"):
            continue
        duration = verifier._minutes(x.end_time) - verifier._minutes(x.start_time)
        city = verifier.item_location(x, kb)
        for f in (w.items[0], w.items[-1]):
            leg = kb["flights"][f.db_lookup_key]
            if f.day == x.day or city not in (leg["from"], leg["to"]):
                continue
            start = (
                verifier._minutes(f.end_time) - 15
                if f.day == 1
                else verifier._minutes(f.start_time) - duration + 15
            )
            if not 360 <= start < 1440 - duration:
                continue
            items = w.items[:i] + w.items[i + 1 :]
            items.insert(
                1 if f.day == 1 else len(items) - 1,
                replace(
                    x,
                    day=f.day,
                    start_time=clock(start),
                    end_time=clock(start + duration),
                ),
            )
            obj = rev.fixed_fields(replace(w, items=items), kb, True)
            v = verdict(obj, inst)
            if v.hard == dict(time=False, cost=True, pace=True) and not rev.itinerary(
                obj, inst, allow_time_violation=True
            ):
                yield obj


def alternatives(p, inst, tok):
    w, l = [rev.parse(p[k]["text"], "travel") for k in rev.SIDES]
    old = p["rejected"]["verdict"]["hard"]
    options = []
    if flights(w) == flights(l):
        options.append(("original", w, l))
    if not old["pace"]:
        options.extend(route_options(p, w, l, inst))
    cache = {}

    def rank(entries):
        pending = list(
            dict.fromkeys(
                a.render()
                for _, u, v in entries
                for a in (u, v)
                if a.render() not in cache
            )
        )
        if pending:
            cache.update(zip(pending, lengths(tok, pending), strict=True))
        best = {}
        for method, u, v in entries:
            a, b = u.render(), v.render()
            gap = cache[a] - cache[b]
            hard = verdict(v, inst).hard
            score = (
                hard != old,
                method != "original",
                mismatches(u, v),
                mismatches(w, u) + mismatches(l, v),
                stable(a + b),
            )
            if gap not in best or score < best[gap][0]:
                best[gap] = (score, method, u, v)
        return best

    best = rank(options)
    if 0 in best:
        return best
    # When an equal-length route is impossible, try genuine single-item near misses.
    for obj in one_edit(w, inst, True):
        v = verdict(obj, inst)
        if v.feasible or sum(not x for x in v.hard.values()) != 1:
            continue
        if rev.itinerary(obj, inst, allow_time_violation=not v.hard["time"]):
            continue
        options.append(("one_edit", w, obj))
    result = rank(options)
    if 0 not in result:
        options.extend(("reschedule", w, obj) for obj in reschedule(w, inst))
        result = rank(options)
    check(result, p["id"])
    return result
