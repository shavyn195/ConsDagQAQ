"""Retail DCCG and verified minimal substitutions (CM-DPO §3.1, App.11–12).

The paper specifies retail semantics but prints only the travel JSON schema.
We use a separate product schema, explicitly recorded in deviation_log.md.
"""
from __future__ import annotations

import itertools
import json
import math
import random
import re
from dataclasses import asdict, dataclass

from .verifier import Verdict

CONSTRAINTS = ("cost", "feature", "compat")
TAU = {"cost": 138.0, "feature": 1.0, "compat": 1.0}
EDIT_KINDS = ("over_budget", "feature_missing", "incompatible")
# App.11 specifies per-category pricing, but no distribution parameters.
CATEGORY_PRICES = {"printer": 180, "cartridge": 45, "console": 300, "headset": 80}
FEATURES = {"printer": ["duplex", "wireless", "colour"], "cartridge": ["high-yield", "recyclable"],
            "console": ["portable", "offline-play", "streaming"], "headset": ["microphone", "noise-cancelling", "wireless"]}
BRANDS = ("Aster", "Birch", "Cobalt", "Dune")
RETAILERS = ("MarketNorth", "ShopRiver", "StoreWest")


@dataclass
class ProductItem:
    name: str
    db_lookup_key: str
    stated_price: float


@dataclass
class RetailPlan:
    items: list[ProductItem]
    total_stated_cost: float

    def render(self) -> str:
        return "<plan>" + json.dumps(asdict(self), ensure_ascii=False, separators=(",", ":")) + "</plan>"


def parse_plan(text: str) -> tuple[RetailPlan | None, str | None]:
    if text.count("<plan>") != 1 or text.count("</plan>") != 1:
        return None, "expected one plan block"
    m = re.search(r"<plan>\s*(\{.*\})\s*</plan>", text, re.DOTALL)
    if not m:
        return None, "missing closed <plan> block"
    try:
        obj = json.loads(m.group(1))
        def number(x):
            return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x >= 0
        if not isinstance(obj, dict) or set(obj) != {"items", "total_stated_cost"}:
            return None, "retail plan requires items and total_stated_cost"
        if not number(obj["total_stated_cost"]) or not isinstance(obj["items"], list) or not obj["items"]:
            return None, "invalid retail items/total"
        items = []
        for it in obj["items"]:
            if not isinstance(it, dict) or set(it) != {"name", "db_lookup_key", "stated_price"}:
                return None, "invalid product item keys"
            if not all(isinstance(it[k], str) and it[k] for k in ("name", "db_lookup_key")) or not number(it["stated_price"]):
                return None, "invalid product item values"
            items.append(ProductItem(**it))
        return RetailPlan(items, obj["total_stated_cost"]), None
    except (ValueError, TypeError) as e:
        return None, str(e)


def edge(a: str, b: str) -> str:
    return "|".join(sorted((a, b)))


def verify_retail(plan: RetailPlan, profile: dict, kb: dict, *, severity_mode="raw", active=None) -> Verdict:
    if severity_mode not in ("raw", "normalized"):
        raise ValueError(f"unknown severity mode: {severity_mode}")
    active = tuple(profile.get("active", CONSTRAINTS) if active is None else active)
    if not active or not set(active) <= set(CONSTRAINTS) or len(set(active)) != len(active):
        raise ValueError(f"invalid retail active constraints: {active}")
    products = kb["products"]
    keys = [it.db_lookup_key for it in plan.items]
    unknown = sorted(set(keys) - products.keys())
    cost = round(sum(products[k]["price"] for k in keys if k in products), 2)
    features = {f for k in keys if k in products for f in products[k]["features"]}
    missing = set(profile["required_features"]) - features
    compat = set(kb["compatibility_edges"])
    conflicts = [edge(a, b) for a, b in itertools.combinations(keys, 2) if edge(a, b) not in compat]
    raw = {"cost": max(0.0, round(cost - profile["budget"], 2)), "feature": float(len(missing)), "compat": float(len(conflicts))}
    hard = {k: raw[k] == 0 for k in CONSTRAINTS}
    # Unknown references are not a zero-cost product; schema-valid hallucinations fail.
    hard["cost"] &= not unknown
    delta = {k: min(1.0, raw[k] / TAU[k]) for k in CONSTRAINTS}
    values = delta if severity_mode == "normalized" else raw
    reasons = ([f"unknown products: {unknown}"] if unknown else []) + ([f"missing features: {sorted(missing)}"] if missing else [])
    if conflicts:
        reasons.append(f"incompatible product pairs: {conflicts}")
    return Verdict(hard, raw, delta, sum(values[k] for k in active) / len(active), cost,
                   not unknown and all(hard[k] for k in active), reasons)


def soft_score(plan: RetailPlan, prefs: list[str], kb: dict) -> float:
    hits = 0
    for it in plan.items:
        p = kb["products"].get(it.db_lookup_key, {})
        hits += bool({p.get("brand"), p.get("retailer")} & set(prefs))
    return hits / len(plan.items) if plan.items else 0.0


def build_world(rng: random.Random, products_per_category: int = 7) -> dict:
    products = {}
    for category, mean in CATEGORY_PRICES.items():
        for i in range(products_per_category):
            key = f"P_{category}_{i}"
            products[key] = {"name": f"{rng.choice(BRANDS)} {category} {i}", "category": category,
                             "price": round(min(1000, max(5, math.exp(rng.gauss(math.log(mean), .5)))), 2),
                             "features": rng.sample(FEATURES[category], rng.randint(0, len(FEATURES[category]))),
                             "brand": rng.choice(BRANDS), "retailer": rng.choice(RETAILERS)}
            products[key]["name"] = f"{products[key]['brand']} {category} {i}"
    edges = [edge(a, b) for a, b in itertools.combinations(products, 2)
             if rng.random() < (.7 if products[a]["category"] == products[b]["category"] else .95)]
    return {"products": products, "compatibility_edges": edges}


def plan_for(keys: list[str], kb: dict) -> RetailPlan:
    return RetailPlan([ProductItem(kb["products"][k]["name"], k, kb["products"][k]["price"]) for k in keys],
                      round(sum(kb["products"][k]["price"] for k in keys), 2))


def system_prompt(profile: dict, kb: dict, prefs: list[str]) -> str:
    # Lossless complement encoding keeps the full 28-product graph in context.
    compat = set(kb["compatibility_edges"])
    projection = {"products": kb["products"], "compatibility_graph": {
        "encoding": "all distinct product pairs EXCEPT incompatible_pairs",
        "incompatible_pairs": [edge(a, b) for a, b in itertools.combinations(kb["products"], 2) if edge(a, b) not in compat]}}
    return ("You are a retail product recommendation assistant.\n"
            "=== HARD CONSTRAINTS (must be satisfied) ===\n"
            f"- Total budget MUST NOT exceed ${profile['budget']:g}\n"
            f"- The bundle must cover all required features: {', '.join(profile['required_features'])}\n"
            "- Every unordered pair of selected products MUST be an edge in the compatibility graph.\n"
            "- Use only products in the ground truth database; all prices come from that database.\n"
            "=== SOFT PREFERENCES (best-effort) ===\n"
            f"- Preferred brands or retailers: {', '.join(prefs)}\n"
            "=== GROUND TRUTH DATABASE ===\n" + json.dumps(projection, separators=(",", ":")) + "\n"
            'Plan JSON schema: {items:[{name:str,db_lookup_key:str,stated_price:number}],total_stated_cost:number}.\n'
            "Output a single <plan>{...JSON...}</plan> block.")


def build_instance(seed: int, world_kwargs=None) -> dict | None:
    rng = random.Random(seed)
    kb = build_world(rng, **(world_kwargs or {}))
    products = kb["products"]
    compat = set(kb["compatibility_edges"])
    for _ in range(100):
        cats = rng.sample(list(CATEGORY_PRICES), rng.choice((2, 3, 4)))
        keys = [rng.choice([k for k, v in products.items() if v["category"] == c]) for c in cats]
        features = sorted({f for k in keys for f in products[k]["features"]})
        if features and all(edge(a, b) in compat for a, b in itertools.combinations(keys, 2)):
            break
    else:
        return None
    plan = plan_for(keys, kb)
    profile = {"budget": round(plan.total_stated_cost * rng.choice((1.02, 1.08, 1.15)), 2),
               "required_features": rng.sample(features, rng.randint(1, min(4, len(features)))), "active": list(CONSTRAINTS)}
    prefs = [rng.choice(BRANDS), rng.choice(RETAILERS)]
    return {"domain": "retail", "seed": seed, "kb": kb, "profile": profile, "prefs": prefs, "gold": plan,
            "verdict": verify_retail(plan, profile, kb), "system_prompt": system_prompt(profile, kb, prefs),
            "query": rng.choice(("Find a reasonably priced bundle that has everything I need and works together.",
                                  "Recommend compatible products with my preferred brands in mind; stay within my means.",
                                  "Help me pick a complete, compatible shopping bundle without overspending."))}


def make_pair(inst: dict, rng: random.Random, kinds=EDIT_KINDS, tier="any") -> dict | None:
    kind = rng.choice(kinds)
    if kind not in EDIT_KINDS:
        raise ValueError(f"unknown retail edit: {kind}")
    target = dict(zip(EDIT_KINDS, CONSTRAINTS))[kind]
    keys = [it.db_lookup_key for it in inst["gold"].items]
    candidates = []
    for index, old in enumerate(keys):
        for key, product in inst["kb"]["products"].items():
            if key in keys or product["category"] != inst["kb"]["products"][old]["category"]:
                continue
            changed = keys.copy()
            changed[index] = key
            plan = plan_for(changed, inst["kb"])
            v = verify_retail(plan, inst["profile"], inst["kb"])
            # A single responsible-entity substitution, with an isolated violation.
            if v.hard[target] or any(not v.hard[k] for k in CONSTRAINTS if k != target):
                continue
            if target == "cost" and tier != "any":
                ratio = v.raw_severity["cost"] / inst["profile"]["budget"]
                actual = "near" if ratio <= .1 else "mid" if ratio <= .5 else "large"
                if tier != actual:
                    continue
            candidates.append((plan, v))
    if not candidates:
        return None
    plan, v = rng.choice(candidates)
    gold_v = verify_retail(inst["gold"], inst["profile"], inst["kb"])
    if not gold_v.feasible or parse_plan(plan.render())[0] is None:
        return None
    vn = verify_retail(plan, inst["profile"], inst["kb"], severity_mode="normalized")
    return {"domain": "retail", "id": f"retail_pair_{inst['seed']}_{kind}", "seed": inst["seed"], "edit_kind": kind,
            "system_prompt": inst["system_prompt"], "query": inst["query"], "profile": inst["profile"], "prefs": inst["prefs"],
            "chosen": {"text": inst["gold"].render(), "soft": soft_score(inst["gold"], inst["prefs"], inst["kb"]), "verdict": gold_v.to_json()},
            "rejected": {"text": plan.render(), "soft": soft_score(plan, inst["prefs"], inst["kb"]), "verdict": v.to_json()},
            "delta_v": v.delta_v, "delta_v_norm": vn.delta_v, "hard_ok": True}


def sft_record(inst: dict) -> dict:
    target = inst["gold"].render()
    trace = (f"<think>The database total is ${inst['verdict'].true_cost:.2f}, within the budget. "
             "The bundle covers every required feature and every selected product pair is compatible.</think>")
    return {"domain": "retail", "id": f"retail_sft_{inst['seed']}", "seed": inst["seed"],
            "system_prompt": inst["system_prompt"], "query": inst["query"], "target": target,
            "target_with_trace": trace + "\n" + target, "profile": inst["profile"], "prefs": inst["prefs"]}
