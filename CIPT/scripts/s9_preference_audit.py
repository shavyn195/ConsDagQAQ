"""Read-only, CPU-only diagnostics for frozen S9. Never re-label or rank training runs."""

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
from itertools import combinations, product
import json
from math import isclose, tanh
from pathlib import Path
from statistics import mean

DATA = Path("data/processed/rtx5090_v1/rtmed_s9_1600")
SERVER = Path("logs/rtx5090_v1/rtmed_s9_1600")
LOCAL = Path("runs/local4060/dual_v1/s9")
MANIFEST = "3ffcad7f1079aa6ffb52e25362ad3da4d5ed4f5a2973c9f3377537da7ee125f5"
SCREEN = "da7e79f37ba9fa4496c8d3edf29e66dc500791436f48241b1249e2b5f033f459"


def check(test, reason):
    if not test:
        raise ValueError(reason)


def verified(path, expected):
    data = path.read_bytes()
    check(sha256(data).hexdigest() == expected, str(path))
    return data


def cents(x):
    v = Decimal(str(x)) * 100
    check(v == int(v), "sub-cent price")
    return int(v)


def plan(row, side):
    text = row[side]["text"]
    check(text.startswith("<plan>") and text.endswith("</plan>"), row["id"])
    return json.loads(text[6:-7])


def retail(row, db, items):
    catalog = db["products"]
    bad = set(db["compatibility_graph"]["incompatible_pairs"])
    brand, store = row["prefs"]
    orig = tuple(i["db_lookup_key"] for i in items)
    categories = [catalog[k]["category"] for k in orig]
    check(len(set(categories)) == len(categories), row["id"])
    pools = [
        [k for k, v in catalog.items() if v["category"] == cat] for cat in categories
    ]
    cap = cents(row["profile"]["budget"])
    required = set(row["profile"]["required_features"])

    def score(keys):
        products = [catalog[k] for k in keys]
        total = sum(cents(p["price"]) for p in products)
        if total > cap or not required.issubset(
            {f for p in products for f in p["features"]}
        ):
            return None
        if any("|".join(sorted(pair)) in bad for pair in combinations(keys, 2)):
            return None
        hits = sum(p["brand"] == brand or p["retailer"] == store for p in products)
        return hits, total

    base = score(orig)
    check(base and isclose(base[0] / len(orig), row["chosen"]["soft"]), row["id"])
    better = []
    strict = []
    brand_all = 0
    soft_preserved = []
    for keys in product(*pools):
        val = score(keys)
        if val is None:
            continue
        brand_all += all(catalog[k]["brand"] == brand for k in keys)
        if val[0] <= base[0]:
            continue
        candidate = (-val[0], val[1], keys)
        better.append(candidate)
        pairs = list(zip(orig, keys, strict=True))
        if val[1] <= base[1] and all(
            set(catalog[k]["features"]) <= set(catalog[j]["features"]) for k, j in pairs
        ):
            strict.append(candidate)
            if all(
                catalog[k][field] != pref or catalog[j][field] == pref
                for k, j in pairs
                for field, pref in (("brand", brand), ("retailer", store))
            ):
                soft_preserved.append(candidate)
    out = dict(
        orig=orig,
        cost=base[1],
        all_brand_options=brand_all,
        brand_missing=all(catalog[k]["brand"] != brand for k in orig),
    )
    for name, pool in (
        ("higher", better),
        ("no_tradeoff", strict),
        ("preserve_hits", soft_preserved),
    ):
        if pool:
            neg_hits, cost, keys = min(pool)
            out[name] = dict(keys=keys, cents=cost, soft=-neg_hits / len(keys))
    return out


def travel(row, db, items):
    tables = dict(
        activity="activities",
        restaurant="restaurants",
        hotel="hotels",
        flight="flights",
    )
    refs = [db[tables[it["type"]]][it["db_lookup_key"]] for it in items]
    prefs = set(row["prefs"])

    def hit(entry):
        return bool(prefs.intersection(entry.get("attrs", [])))

    hits = sum(map(hit, refs))
    check(isclose(hits / len(items), row["chosen"]["soft"]), row["id"])
    # One substitution with the same type and city, preserving the schedule.
    # Preserve even unrequested attributes. This is a lower bound, not a global optimum.
    for i, (it, ref) in enumerate(zip(items, refs, strict=True)):
        if it["type"] == "flight" or hit(ref):
            continue
        for k, alt in db[tables[it["type"]]].items():
            if (
                ref["city"] == alt["city"]
                and hit(alt)
                and cents(alt["price"]) <= cents(ref["price"])
                and set(ref.get("attrs", [])) <= set(alt.get("attrs", []))
                and all(x["db_lookup_key"] != k for x in items)
            ):
                return dict(swap=dict(index=i, key=k, soft=(hits + 1) / len(items)))
    return {}


def audit(folder):
    manifest = json.loads(verified(DATA / "manifest.json", MANIFEST))
    pairs, held = (
        [json.loads(l) for l in verified(DATA / n, manifest["sha256"][n]).splitlines()]
        for n in ("pairs.jsonl", "eval.jsonl")
    )
    payload = json.loads(verified(folder / "screen.json", SCREEN))
    check(
        len(pairs) == 1600
        and len(held) == 320
        and payload["identity"]["manifest"] == MANIFEST,
        "wrong release",
    )
    rows = pairs + held
    check(len({x["id"] for x in rows}) == 1920, "duplicate IDs")
    cases = []
    for x, y in zip(rows, payload["results"], strict=True):
        check(x["id"] == y["id"], "order")
        case = dict(id=x["id"], domain=x["domain"], code=y["code"], finish=y["finish"])
        cases.append(case)
        if "chosen" not in x:
            continue
        check(
            x["hard_ok"]
            and x["chosen"]["verdict"]["feasible"]
            and not x["rejected"]["verdict"]["feasible"],
            x["id"],
        )
        db = json.JSONDecoder().raw_decode(
            x["system_prompt"].split("=== GROUND TRUTH DATABASE ===")[1].lstrip()
        )[0]
        items = plan(x, "chosen")["items"]
        diff = len(items) - len(plan(x, "rejected")["items"])
        case.update((retail if x["domain"] == "retail" else travel)(x, db, items))
        gain = x["chosen"]["soft"] - x["rejected"]["soft"]
        # At equal policy/reference log probabilities, relative to the scalar
        # DPO derivative w.r.t. delta. This is not a parameter gradient norm.
        margin = 1.5 * tanh(0.01 * x["delta_v_norm"])
        case.update(
            soft_gain=gain,
            # Libm differs at the last bit between Windows and Linux.
            margin=round(margin, 12),
            extra_at_zero=round(tanh(margin / 2) + 0.3 * max(0, gain), 12),
            diff=diff,
            pace_failed=not x["rejected"]["verdict"]["hard"].get("pace", True),
        )
    train = cases[:1600]
    t = [c for c in train if c["domain"] == "travel"]
    r = [c for c in train if c["domain"] == "retail"]
    summary = dict(
        screen=Counter(c["code"] for c in cases),
        n=len(train),
        zero_soft=sum(x["chosen"]["soft"] == 0 for x in pairs),
        active=sum(c["soft_gain"] > 0 for c in train),
        by_domain={
            domain: dict(
                n=len(group),
                active=sum(c["soft_gain"] > 0 for c in group),
                zero=sum(
                    x["chosen"]["soft"] == 0 for x in pairs if x["domain"] == domain
                ),
            )
            for domain, group in (("travel", t), ("retail", r))
        },
        retail={
            k: Counter(c["code"] for c in r if k in c)
            for k in ("higher", "no_tradeoff", "preserve_hits")
        },
        travel_swaps=sum("swap" in c for c in t),
        longer=Counter(
            "pace" if c["pace_failed"] else "other" for c in t if c["diff"] > 0
        ),
        ties=sum(c["diff"] == 0 for c in t),
        approx_mean_margin=mean(c["margin"] for c in train),
        relative_extra_at_zero=mean(c["extra_at_zero"] for c in train),
    )
    return dict(manifest=MANIFEST, screen=SCREEN, summary=summary, cases=cases)


def replay(out):
    """Cross-check hypothetical alternatives without writing any training pairs."""
    import sys

    sys.path.insert(0, str(Path("cmd-dpo/scripts").resolve()))
    import review4060 as rev
    from cmdpo import retail as shop, verifier

    rows = verified(
        DATA / "pairs.jsonl",
        json.loads(verified(DATA / "manifest.json", MANIFEST))["sha256"]["pairs.jsonl"],
    )
    counts = Counter()
    for line, case in zip(rows.splitlines(), out["cases"][:1600], strict=True):
        row = json.loads(line)
        check(row["id"] == case["id"], "mismatched pair")
        tag = "swap" if row["domain"] == "travel" else "preserve_hits"
        if tag not in case:
            continue
        inst = rev.world(row["domain"], row["seed"])
        db = inst["kb"]
        alt = case[tag]
        if tag == "swap":
            obj = rev.parse(row["chosen"]["text"], "travel")
            obj.items[alt["index"]].db_lookup_key = alt["key"]
            obj = rev.fixed_fields(obj, db, True)
            check(not rev.itinerary(obj, inst), "invalid trip")
            check(
                verifier.verify_travel(
                    obj, row["profile"], db, validation="robustness"
                ).feasible,
                "strict trip",
            )
            verify, score = verifier.verify_travel, verifier.soft_score
        else:
            obj = shop.plan_for(alt["keys"], db)
            verify, score = shop.verify_retail, shop.soft_score
        candidate = rev.parse(obj.render(), row["domain"])
        v = verify(candidate, row["profile"], db)
        check(
            v.feasible
            and cents(v.true_cost) <= cents(row["chosen"]["verdict"]["true_cost"]),
            row["id"],
        )
        check(
            score(candidate, row["prefs"], db) == alt["soft"] > row["chosen"]["soft"],
            "soft score",
        )
        counts[tag] += 1
        counts["new_positive"] += int(
            case["soft_gain"] <= 0 and alt["soft"] > row["rejected"]["soft"]
        )
    return counts


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--server", action="store_true")
    p.add_argument("--save", type=Path)
    p.add_argument("--replay", action="store_true")
    args = p.parse_args()
    out = audit(SERVER if args.server else LOCAL)
    if args.replay:
        print("Verified alternatives", dict(replay(out)))
    data = (json.dumps(out, sort_keys=True, ensure_ascii=False) + "\n").encode()
    if args.save:
        with args.save.open("xb") as f:
            f.write(data)
    print(sha256(data).hexdigest(), json.dumps(out["summary"], sort_keys=True))
