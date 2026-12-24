"""DCCG：程序化知识库 + 约束画像 + Prompt 投影（论文 §3、App.11、App.13）。

每个实例从零生成一份局部知识库 K_local（航班/酒店/餐厅/活动 + 城市间行程时间矩阵），
约束画像 p = ⟨β budget, 旅行天数窗, η 最少地点数, Λ 软偏好属性⟩，
再用确定性函数 T 把画像投影成系统提示 s（App.13.1 模板）。
"""
from __future__ import annotations

import json
import math
import random

from .verifier import CONSTRAINTS

# App.11：对数正态参数（µ 为均值尺度，σ 为 log 空间标准差）
PRICE_DIST = {"flights": (180.0, 0.5), "hotels": (130.0, 0.6), "activities": (40.0, 0.8)}
RESTAURANT_DIST = (30.0, 0.6)  # 论文未说明餐厅价格分布，自行设定（见 deviation_log）
HOTEL_ATTRS = ["boutique", "cheap", "family-friendly", "luxury", "scenic"]
ACTIVITY_ATTRS = ["scenic", "cultural", "outdoor", "food"]
RESTAURANT_ATTRS = ["cheap", "fine-dining", "local"]
_PREFIX = ["Cedar", "Aurora", "Maple", "Harbor", "Willow", "Stone", "Silver", "Moss", "Coral", "Juniper", "Ivy", "Ember"]
_SUFFIX = ["Falls", "Bay", "Springs", "Point", "Hollow", "Grove"]
CITY_POOL = [f"{a} {b}" for a in _PREFIX for b in _SUFFIX]  # 72 个候选名，按 seed 取 48 个
N_CANDIDATE_CITIES = 48


def _lognormal(rng: random.Random, mu: float, sigma: float, lo: float = 8.0, hi: float = 900.0) -> float:
    v = math.exp(rng.gauss(math.log(mu), sigma))
    return round(min(max(v, lo), hi), 2)


def _city_names(rng: random.Random, n: int) -> list[str]:
    pool = CITY_POOL[:N_CANDIDATE_CITIES]
    rng.shuffle(pool)
    return pool[:n]


def build_world(rng: random.Random, *, n_cities: int = 4, hotels_per_city: int = 3,
                restaurants_per_city: int = 5, activities_per_city: int = 3) -> dict:
    """生成 K_local：home + n_cities-1 个可访问城市；城市间有双向航班。"""
    cities = _city_names(rng, n_cities)
    # App.11: one city-pair matrix across worlds, regardless of instance seed.
    map_rng = random.Random(0)
    coords = {c: (map_rng.uniform(0, 100), map_rng.uniform(0, 100))
              for c in CITY_POOL[:N_CANDIDATE_CITIES]}
    travel_time = {}
    for a in cities:
        for b in cities:
            d = math.dist(coords[a], coords[b])
            travel_time[f"{a}|{b}"] = 0 if a == b else int(round((60 + 2 * d) / 5.0) * 5)
    kb = {"cities": cities, "home": cities[0], "flights": {}, "hotels": {}, "restaurants": {}, "activities": {},
          "travel_time": travel_time}

    def slug(s: str) -> str:
        return s.replace(" ", "")

    for a in cities:
        for b in cities:
            if a != b:
                k = f"FL_{slug(a)}_{slug(b)}"
                kb["flights"][k] = {"from": a, "to": b, "price": _lognormal(rng, *PRICE_DIST["flights"]),
                                    "duration": max(60, travel_time[f"{a}|{b}"] + 30)}
    for c in cities[1:]:
        for i in range(hotels_per_city):
            k = f"HT_{slug(c)}_{i}"
            kb["hotels"][k] = {"city": c, "price": _lognormal(rng, *PRICE_DIST["hotels"], lo=40, hi=600),
                               "attrs": rng.sample(HOTEL_ATTRS, rng.choice([0, 1, 1, 2]))}
        for i in range(restaurants_per_city):
            k = f"RS_{slug(c)}_{i}"
            kb["restaurants"][k] = {"city": c, "price": _lognormal(rng, *RESTAURANT_DIST, lo=5, hi=120),
                                    "attrs": rng.sample(RESTAURANT_ATTRS, rng.choice([0, 1, 1]))}
        for i in range(activities_per_city):
            k = f"AT_{slug(c)}_{i}"
            kb["activities"][k] = {"city": c, "price": _lognormal(rng, *PRICE_DIST["activities"], lo=5, hi=200),
                                   "attrs": rng.sample(ACTIVITY_ATTRS, rng.choice([0, 1, 1]))}
    return kb


def sample_prefs(rng: random.Random, kb: dict) -> list[str]:
    pool = sorted({a for t in ("hotels", "activities", "restaurants") for e in kb[t].values() for a in e["attrs"]})
    return rng.sample(pool, min(len(pool), rng.choice([1, 1, 2])))


def soft_attrs(kb: dict, prefs: list[str]) -> list[str]:
    return sorted(set(prefs))


def system_prompt(profile: dict, kb: dict, prefs: list[str]) -> str:
    """App.13.1 System Prompt Projection：硬约束为绝对要求，软约束为偏好，附 ground-truth DB。"""
    kb_json = json.dumps({k: v for k, v in kb.items() if k != "travel_time"},
                         ensure_ascii=False, separators=(",", ":"))
    tt = {k: v for k, v in kb["travel_time"].items() if k.split("|")[0] != k.split("|")[1]}
    return (
        "You are a travel planning assistant.\n"
        "=== HARD CONSTRAINTS (must be satisfied) ===\n"
        f"- Total budget MUST NOT exceed ${profile['budget']:g}\n"
        f"- Travel dates: {profile.get('start_date', 'Day 1')} to {profile.get('end_date', 'Day ' + str(profile['days']))}; "
        f"day numbers 1..{profile['days']} are offsets from the start date\n"
        f"- Home city: {kb['home']}; available cities: {', '.join(kb['cities'])}\n"
        f"- Visit at least {profile['eta']} distinct cities/attractions\n"
        "- All transit gaps (next.start - current.end) must be at least the travel duration from the database\n"
        "=== SOFT PREFERENCES (best-effort) ===\n"
        f"- Preferred attributes: {', '.join(prefs) if prefs else 'none'}\n"
        "- Honour these when possible, NEVER violate hard constraints\n"
        "=== GROUND TRUTH DATABASE ===\n"
        f"{kb_json}\n"
        "Travel durations (minutes) between cities: " + json.dumps(tt, separators=(",", ":")) + "\n"
        "Plan JSON schema: {items:[{name:str,type:\"flight\"|\"hotel\"|\"restaurant\"|\"activity\",day:int,"
        "start_time?:\"HH:MM\",end_time?:\"HH:MM\",stated_price:number,db_lookup_key:str}],"
        "total_stated_cost:number,destinations_visited:[str]} (one hotel item per night).\n"
        "Output a single <plan>{...JSON...}</plan> block."
    )


# App.13.2 逆向查询：禁止出现数字。论文用 π_aux（LLM）生成，这里用无数字模板（见 deviation_log）。
_QUERIES = [
    "Looking for a {span} escape{pref}; cheap flights are fine if the hotels are fun.",
    "I want a {span} trip{pref} without spending too much. Keep it relaxed.",
    "Plan a {span} getaway{pref}. I'd rather not state numbers, just make it work.",
    "Show me a {span} itinerary{pref} that feels special but stays reasonable.",
]
_SPANS = {2: "short weekend", 3: "long weekend", 4: "four-day", 5: "five-day"}


def inverse_query(rng: random.Random, profile: dict, prefs: list[str]) -> str:
    span = _SPANS.get(profile["days"], f"{profile['days']}-day")
    pref = f" with a focus on {prefs[0]}" if prefs else ""
    return rng.choice(_QUERIES).format(span=span, pref=pref)


def make_profile(budget: float, days: int, eta: int, active=CONSTRAINTS) -> dict:
    return {"budget": float(budget), "days": int(days), "eta": int(eta), "active": list(active)}
