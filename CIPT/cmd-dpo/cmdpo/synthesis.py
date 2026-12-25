"""SynPlan-R 合成管线的程序化实现（论文 §4、Alg.1）。

论文原版：y_l 由 GPT-4o-mini 生成，y_w 由 o3-mini 做 RT-MED 最小编辑。
本实现在不调用 API 的情况下保持配对的关键性质——
  (1) y_w 硬约束全满足；(2) y_l 至少违反一条硬约束；(3) 二者只在"责任实体"上不同（最小编辑）。
做法：先程序化构造可行计划 y_w，再对其做单点破坏得到 y_l（或反过来插入一个目的地修复 pace），
最后一律用符号验证器重新判决，不信任构造时的标签（Alg.1 第 7 行）。
"""
from __future__ import annotations

import copy
import random
from datetime import date, timedelta

from . import dccg
from .schema import Plan, PlanItem
from .verifier import verify_travel, soft_score

TYPE_TABLE = {"flight": "flights", "hotel": "hotels", "restaurant": "restaurants", "activity": "activities"}
EDIT_KINDS = ("over_budget", "time_shift", "pace")


def _slug(s: str) -> str:
    return s.replace(" ", "")


def _t(mins: int) -> str:
    mins = min(max(int(mins), 0), 23 * 60 + 59)  # HH:MM 合法范围
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _round5(x: float) -> int:
    return int((int(x) + 4) // 5 * 5)


def _item(name_type: str, day: int, key: str, kb: dict, start=None, end=None) -> PlanItem:
    ent = kb[TYPE_TABLE[name_type]][key]
    city = ent.get("to") if name_type == "flight" else ent["city"]
    name = f"{name_type.title()} {key.split('_', 1)[1]}"
    return PlanItem(name=name, type=name_type, day=day, db_lookup_key=key, stated_price=float(ent["price"]),
                    start_time=start, end_time=end)


def _pick(table: str, city: str, prefs: list[str], rng: random.Random, kb: dict) -> str:
    """优先选带软偏好属性的实体（软约束 best-effort），在其中选最便宜的，为 y_l 留出更贵的替代项。"""
    cands = [(k, e) for k, e in kb[table].items() if e["city"] == city]
    liked = [(k, e) for k, e in cands if set(e["attrs"]) & set(prefs)]
    pool = liked if liked else cands
    return min(pool, key=lambda ke: (ke[1]["price"], ke[0]))[0]


def _meal(kb: dict, city: str, prefs: list[str], rng: random.Random, day: int, start: str, end: str) -> PlanItem:
    return _item("restaurant", day, _pick("restaurants", city, prefs, rng, kb), kb, start, end)


def _daytrip_activity(kb: dict, city: str, prefs: list[str], rng: random.Random, day: int,
                      earliest: int) -> tuple[PlanItem, str]:
    """跨城 day trip：从 city 出发去邻近城市 other，间隙恰好等于行程时间（最紧的可满足安排）。
    返回 (活动条目, 回城后午餐的开始时间)。"""
    other = rng.choice([c for c in kb["cities"] if c not in (city, kb["home"])])
    go = kb["travel_time"][f"{city}|{other}"]
    back = kb["travel_time"][f"{other}|{city}"]
    start = _t(_round5(earliest + go))
    end = int(start[:2]) * 60 + int(start[3:]) + 120
    lunch = _t(max(13 * 60, end + back))
    return _item("activity", day, _pick("activities", other, prefs, rng, kb), kb, start, _t(end)), lunch


def build_gold_plan(kb: dict, visits: list[str], prefs: list[str], rng: random.Random,
                    *, with_daytrip: bool = False) -> Plan:
    """构造满足全部硬约束的计划：home → visits… → home，每个访问城市住 ≥1 晚。"""
    home = kb["home"]
    nights = [1] * (len(visits) - 1) + [rng.choice([1, 2])]
    items: list[PlanItem] = []
    day = 1
    prev = home
    for ci, city in enumerate(visits):
        fl = f"FL_{_slug(prev)}_{_slug(city)}"
        arrive = 420 + kb["flights"][fl]["duration"]
        items.append(_item("flight", day, fl, kb, "07:00", _t(arrive)))
        for n in range(nights[ci]):
            items.append(_item("hotel", day, _pick("hotels", city, prefs, rng, kb), kb))
            if n == 0:  # 抵达日：下午可安排 day trip
                if with_daytrip and len(kb["cities"]) > 2:
                    act, lunch = _daytrip_activity(kb, city, prefs, rng, day, arrive)
                    items.append(act)
                    items.append(_meal(kb, city, prefs, rng, day, lunch, _t(int(lunch[:2]) * 60 + 60)))
                else:
                    items.append(_item("activity", day, _pick("activities", city, prefs, rng, kb), kb, "14:00", "16:00"))
                    items.append(_meal(kb, city, prefs, rng, day, "19:00", "20:30"))
            else:  # 完整日
                items.append(_meal(kb, city, prefs, rng, day, "08:00", "09:00"))
                if with_daytrip and len(kb["cities"]) > 2:
                    act, lunch = _daytrip_activity(kb, city, prefs, rng, day, 9 * 60)
                    items.append(act)
                else:
                    items.append(_item("activity", day, _pick("activities", city, prefs, rng, kb), kb, "10:00", "12:00"))
                    lunch = "13:00"
                lunch_end = int(lunch[:2]) * 60 + int(lunch[3:]) + 60
                items.append(_meal(kb, city, prefs, rng, day, lunch, _t(lunch_end)))
                pm_start = min(max(15 * 60, lunch_end + 30), 21 * 60)
                items.append(_item("activity", day, _pick("activities", city, prefs, rng, kb), kb, _t(pm_start), _t(pm_start + 120)))
                dinner = min(max(19 * 60, pm_start + 150), 22 * 60)
                items.append(_meal(kb, city, prefs, rng, day, _t(dinner), _t(dinner + 90)))
            day += 1
        prev = city
    items.append(_item("flight", day, f"FL_{_slug(prev)}_{_slug(home)}", kb, "07:00",
                      _t(420 + kb["flights"][f"FL_{_slug(prev)}_{_slug(home)}"]["duration"])))
    return Plan(items=items, total_stated_cost=0.0, destinations_visited=list(visits))


def build_instance(seed: int, world_kwargs: dict | None = None) -> dict | None:
    """采样一个 DCCG 实例（KB + 画像 + 可行计划）；构造失败返回 None。"""
    rng = random.Random(seed)
    kb = dccg.build_world(rng, **(world_kwargs or {}))
    prefs = dccg.sample_prefs(rng, kb)
    n_visits = rng.choice([2, 2, 3]) if len(kb["cities"]) > 3 else 2
    if len(kb["cities"]) - 1 < n_visits:
        return None
    visits = rng.sample(kb["cities"][1:], n_visits)
    plan = build_gold_plan(kb, visits, prefs, rng, with_daytrip=rng.random() < 0.5)
    verdict = verify_travel(plan, {"budget": float("inf"), "eta": n_visits}, kb)
    slack = rng.choice([0.08, 0.15, 0.25])
    budget = round(verdict.true_cost * (1 + slack), 2)
    profile = dccg.make_profile(budget=budget, days=max(i.day for i in plan.items), eta=n_visits)
    start = date(2027, 1, 1) + timedelta(days=seed % 365)
    profile.update(start_date=start.isoformat(), end_date=(start + timedelta(days=profile["days"] - 1)).isoformat())
    plan.total_stated_cost = verdict.true_cost
    final = verify_travel(plan, profile, kb)
    from .schema import parse_plan
    if not final.feasible or parse_plan(plan.render())[0] is None:  # gold 必须既可行又严格符合 schema
        return None
    return {"seed": seed, "kb": kb, "profile": profile, "prefs": prefs, "gold": plan,
            "system_prompt": dccg.system_prompt(profile, kb, prefs),
            "query": dccg.inverse_query(rng, profile, prefs), "verdict": final}


# ---------------- 最小编辑破坏 ----------------
def _swaps_over_budget(inst: dict, tier: str) -> list:
    """列出使总成本超预算的"最少实体替换"方案：先试单个替换，不行再试两处替换。"""
    plan, kb, budget = inst["gold"], inst["kb"], inst["profile"]["budget"]
    base = inst["verdict"].true_cost
    if tier not in ("any","near","mid","large"):
        raise ValueError(f"Invalid budget tier {tier}")
    def matches(r):
        return tier == "any" or tier == ("near" if r <= .10 else "mid" if r <= .50 else "large")
    singles = []
    for idx, it in enumerate(plan.items):
        if it.type == "flight":
            continue
        cur = kb[TYPE_TABLE[it.type]][it.db_lookup_key]["price"]
        city = kb[TYPE_TABLE[it.type]][it.db_lookup_key]["city"]
        for k, e in kb[TYPE_TABLE[it.type]].items():
            if e["city"] == city and e["price"] > cur:
                overshoot = base - cur + e["price"] - budget
                if overshoot > 0:
                    singles.append(([(idx, k)], overshoot / budget))
    if not singles:  # 两处替换
        ups = []
        for idx, it in enumerate(plan.items):
            if it.type == "flight":
                continue
            cur = kb[TYPE_TABLE[it.type]][it.db_lookup_key]["price"]
            city = kb[TYPE_TABLE[it.type]][it.db_lookup_key]["city"]
            best = max((e["price"] for e in kb[TYPE_TABLE[it.type]].values() if e["city"] == city), default=cur)
            if best > cur:
                ups.append((best - cur, idx, city, it.type))
        ups.sort(reverse=True)
        for i in range(len(ups)):
            for j in range(i + 1, len(ups)):
                d1, idx1, c1, t1 = ups[i]
                d2, idx2, c2, t2 = ups[j]
                if idx1 == idx2:
                    continue
                overshoot = base + d1 + d2 - budget
                if overshoot > 0 and matches(overshoot / budget):
                    k1 = max((k for k, e in kb[TYPE_TABLE[t1]].items() if e["city"] == c1), key=lambda k: kb[TYPE_TABLE[t1]][k]["price"])
                    k2 = max((k for k, e in kb[TYPE_TABLE[t2]].items() if e["city"] == c2), key=lambda k: kb[TYPE_TABLE[t2]][k]["price"])
                    return [[(idx1, k1), (idx2, k2)]]
    return [s for s, r in singles if matches(r)]


def corrupt_over_budget(inst: dict, rng: random.Random, tier: str = "any") -> Plan | None:
    """Hypothesis 1（near-miss）：把责任实体换成同城更贵的同类型实体，使总成本超出预算。"""
    cands = _swaps_over_budget(inst, tier)
    if not cands:
        return None
    # 一半概率优先选"去掉软偏好属性"的替换，使 S̄(y_w) > S̄(y_l) 的软约束项有足够样本
    liked = [c for c in cands if set(inst["kb"][TYPE_TABLE[inst["gold"].items[c[0][0]].type]][inst["gold"].items[c[0][0]].db_lookup_key].get("attrs", [])) & set(inst["prefs"])
             and not set(inst["kb"][TYPE_TABLE[inst["gold"].items[c[0][0]].type]][c[0][1]].get("attrs", [])) & set(inst["prefs"])]
    swaps = rng.choice(liked if liked and rng.random() < 0.5 else cands)
    items = copy.deepcopy(inst["gold"].items)
    for idx, key in swaps:
        old = items[idx]
        items[idx] = _item(old.type, old.day, key, inst["kb"], old.start_time, old.end_time)
    # 编辑后重算 stated 总价：保留原 total 会与 items 之和不一致，成为模型可利用的标签捷径
    return Plan(items=items, total_stated_cost=round(sum(it.stated_price for it in items), 2),
                destinations_visited=list(inst["gold"].destinations_visited))


def corrupt_time_shift(inst: dict, rng: random.Random, shift: int | None = None) -> Plan | None:
    """把跨城条目（day trip）的开始时间提前，使 transit gap 小于数据库中的行程时间。"""
    plan, kb = inst["gold"], inst["kb"]
    ordered = range(len(plan.items))
    cands = []
    for a, b in zip(ordered, ordered[1:]):
        ca, cb = plan.items[a], plan.items[b]
        if cb.day != ca.day or cb.day - ca.day > 1 or not cb.start_time or not ca.end_time:
            continue
        from .verifier import item_location
        try:
            if item_location(ca, kb) != item_location(cb, kb):
                cands.append(b)
        except KeyError:
            continue
    if not cands:
        return None
    idx = rng.choice(cands)
    shift = shift or rng.choice([30, 60, 120, 180])

    def mins(s):
        h, m = s.split(":")
        return int(h) * 60 + int(m)

    items = copy.deepcopy(plan.items)
    it = items[idx]
    s = mins(it.start_time) - shift
    if s < 0:
        return None
    items[idx] = PlanItem(it.name, it.type, it.day, it.db_lookup_key, it.stated_price, _t(s), _t(mins(it.end_time) - shift))
    candidate = Plan(items=items, total_stated_cost=plan.total_stated_cost, destinations_visited=list(plan.destinations_visited))
    return candidate if not verify_travel(candidate, inst["profile"], kb).hard["time"] else None


def corrupt_pace(inst: dict, rng: random.Random) -> Plan | None:
    """Keep all dates and item counts. Spend the final leg locally, losing one destination."""
    plan, kb = inst["gold"], inst["kb"]
    visits = plan.destinations_visited
    if len(visits) < 2:
        return None
    previous, last = visits[-2:]
    current = kb["home"]
    local = set(visits[:-1])
    items = []
    for old in plan.items:
        kind, key = old.type, old.db_lookup_key
        if kind == "flight":
            dest = kb["flights"][key]["to"]
            if dest == last:
                kind = "activity"
                key = _pick("activities", previous, inst["prefs"], rng, kb)
            elif dest == kb["home"]:
                key = f"FL_{_slug(previous)}_{_slug(dest)}"
                items.append(_item(kind,old.day,key,kb,"07:00",_t(420 + kb["flights"][key]["duration"])))
                continue
            else:
                current = dest
        elif kb[TYPE_TABLE[kind]][key]["city"] not in local:
            key = _pick(TYPE_TABLE[kind],current,inst["prefs"],rng,kb)
        items.append(_item(kind,old.day,key,kb,old.start_time,old.end_time))
    candidate = Plan(items,round(sum(x.stated_price for x in items),2),list(visits[:-1]))
    v = verify_travel(candidate,inst["profile"],kb)
    return candidate if not v.hard["pace"] and v.hard["time"] and v.hard["cost"] else None


def make_pair(inst: dict, rng: random.Random, kinds=EDIT_KINDS) -> dict | None:
    """Alg.1：生成 (s, x, y_w, y_l, ΔV, S̄)，仅当 V_hard(y_w)=1 且 y_l 至少违反一条硬约束时保留。"""
    kind = rng.choice(kinds)
    if kind == "over_budget":
        y_l = corrupt_over_budget(inst, rng)
    elif kind == "time_shift":
        y_l = corrupt_time_shift(inst, rng)
    else:
        y_l = corrupt_pace(inst, rng)
    if y_l is None:
        return None
    profile, kb = inst["profile"], inst["kb"]
    vw = inst["verdict"]
    from .schema import parse_plan
    if parse_plan(y_l.render())[0] is None:  # 破坏后的计划也必须严格符合 schema（Alg.1：schema 失败的样本不进 D）
        return None
    active = profile.get("active")
    vl = verify_travel(y_l, profile, kb, active=active)
    if not vw.feasible or vl.feasible:
        return None
    vl_norm = verify_travel(y_l, profile, kb, severity_mode="normalized", active=active)
    y_w, y_l = consistent_metadata(inst["gold"], kb), consistent_metadata(y_l, kb)
    return {
        "id": f"pair_{inst['seed']}_{kind}", "edit_kind": kind, "seed": inst["seed"],
        "system_prompt": inst["system_prompt"], "query": inst["query"],
        "chosen": {"text": y_w.render(), "soft": soft_score(y_w, inst["prefs"], kb), "verdict": vw.to_json()},
        "rejected": {"text": y_l.render(), "soft": soft_score(y_l, inst["prefs"], kb), "verdict": vl.to_json()},
        "delta_v": float(vl.delta_v),          # 正文尺度（默认；权重 1/|C_hard|，随 active 变化）
        "delta_v_norm": float(vl_norm.delta_v),  # 附录 12.3 归一化尺度（δ∈[0,1]）
        "hard_ok": True, "profile": profile, "prefs": inst["prefs"],
    }


def rationale(inst: dict) -> str:
    """SFT 阶段附带的 reasoning trace（论文用教师生成；这里用程序化模板，见 deviation_log）。"""
    p, v, prefs = inst["profile"], inst["verdict"], inst["prefs"]
    plan = consistent_metadata(inst["gold"], inst["kb"])
    hits = sum(1 for it in inst["gold"].items if set(inst["kb"][TYPE_TABLE[it.type]][it.db_lookup_key].get("attrs", [])) & set(prefs))
    return (f"<think>Hard constraints: budget ${p['budget']:g}, at least {p['eta']} distinct places, "
            f"transit gaps must cover travel time. This plan costs ${v.true_cost:.2f}, which is under the budget; "
            f"it visits {len(plan.destinations_visited)} places ({', '.join(plan.destinations_visited)}); "
            f"every inter-city gap covers the travel duration. Soft preference {', '.join(prefs) if prefs else 'none'}: "
            f"{hits} items match.</think>")


def consistent_metadata(plan: Plan, kb: dict) -> Plan:
    """Recompute both labels' redundant metadata; day trips count as visited cities too."""
    from .verifier import item_location
    out = copy.deepcopy(plan)
    out.total_stated_cost = round(sum(it.stated_price for it in out.items), 2)
    out.destinations_visited = list(dict.fromkeys(item_location(it, kb) for it in out.items
                                                if item_location(it, kb) != kb.get("home")))
    return out


def sft_record(inst: dict) -> dict:
    target = consistent_metadata(inst["gold"], inst["kb"]).render()
    return {"id": f"sft_{inst['seed']}", "system_prompt": inst["system_prompt"], "query": inst["query"],
            "target_with_trace": rationale(inst) + "\n" + target, "target": target,
            "profile": inst["profile"], "prefs": inst["prefs"]}


def synthesize(n: int | None = None, seed: int = 0, world_kwargs: dict | None = None, kinds=EDIT_KINDS,
               pair_tries: int = 6, target_pairs: int | None = None, target_eval: int | None = None,
               max_instances: int | None = None, domain: str = "travel") -> dict:
    """返回 SFT、verified pairs 和 held-out 评测样本。

    ``n`` 保留旧协议的“原始实例数”语义。论文报告的是 verified pairs，
    因而新协议可传 ``target_pairs``，循环合成直到达到精确 pair 数（随后截断
    到目标数）。两种模式互斥；旧调用不受影响。
    """
    if domain not in ("travel", "retail"):
        raise ValueError(f"unknown domain: {domain}")
    build, make, to_sft = build_instance, make_pair, sft_record
    if domain == "retail":
        from . import retail
        build, make, to_sft = retail.build_instance, retail.make_pair, retail.sft_record
        if kinds == EDIT_KINDS:
            kinds = retail.EDIT_KINDS
    if (n is None) == (target_pairs is None):
        raise ValueError("synthesize requires exactly one of n or target_pairs")
    if target_pairs is not None and target_pairs < 1:
        raise ValueError("target_pairs must be positive")
    if n is not None and n < 1:
        raise ValueError("n must be positive")
    if target_pairs is not None and target_eval is None:
        target_eval = max(1, target_pairs // 4)
    if target_eval is not None and target_eval < 1:
        raise ValueError("target_eval must be positive")
    limit = max_instances or ((n * 4) if n is not None else max(10_000, (target_pairs + target_eval) * 2))
    sft, pairs, evals = [], [], []
    stats = {"instances": 0, "failed_instances": 0, "pair_candidates": 0, "pair_accepted": 0,
             "by_kind": {}, "target_pairs": target_pairs, "target_eval": target_eval, "instance_target": n}
    s = seed
    def done() -> bool:
        return ((len(sft) + len(evals) >= n) if n is not None else
                (len(pairs) >= target_pairs and len(evals) >= target_eval))
    while not done() and s < seed + limit:
        inst = build(s, world_kwargs)
        s += 1
        if inst is None:
            stats["failed_instances"] += 1
            continue
        stats["instances"] += 1
        if len(evals) * 4 <= len(sft):  # 1:4 留出
            evals.append({"domain": domain, "seed": inst["seed"], "id": f"{domain}_eval_{inst['seed']}", "system_prompt": inst["system_prompt"], "query": inst["query"],
                          "profile": inst["profile"], "prefs": inst["prefs"], "kb": inst["kb"]})
            continue
        sr = to_sft(inst)
        sr.update(domain=domain, seed=inst["seed"])
        sft.append(sr)
        rng = random.Random(10_000 + inst["seed"])
        for _ in range(pair_tries):
            stats["pair_candidates"] += 1
            pr = make(inst, rng, kinds)
            if pr:
                pr["domain"] = domain
                pairs.append(pr)
                stats["pair_accepted"] += 1
                stats["by_kind"][pr["edit_kind"]] = stats["by_kind"].get(pr["edit_kind"], 0) + 1
                break
    if target_pairs is not None and len(pairs) > target_pairs:
        pairs = pairs[:target_pairs]
        stats["pair_accepted"] = len(pairs)
    if target_eval is not None and len(evals) > target_eval:
        evals = evals[:target_eval]
    stats["acceptance_rate"] = round(stats["pair_accepted"] / max(1, stats["pair_candidates"]), 4)
    stats["target_reached"] = (target_pairs is None or (len(pairs) == target_pairs and len(evals) == target_eval))
    if target_pairs is not None and not stats["target_reached"]:
        raise RuntimeError(f"Unable to synthesize target_pairs={target_pairs}, target_eval={target_eval}; got pairs={len(pairs)}, eval={len(evals)} after {stats['instances']} instances")
    return {"sft": sft, "pairs": pairs, "eval": evals, "stats": stats}


def synthesize_mixed(*, target_pairs: int = 15000, target_eval: int = 3000, seed: int = 0,
                     world_kwargs=None, retail_world_kwargs=None, max_instances=None) -> dict:
    """Table 2's 56:44 domain ratio; SFT contains only verified pair winners.

    Benchmark labels are never used. Internal held-out worlds are disjoint by
    (domain, seed). Shuffling is deterministic and shared by all training arms.
    """
    if target_pairs < 2 or target_eval < 2:
        raise ValueError("mixed synthesis requires at least two pairs and two eval worlds")
    travel_n = max(1, min(target_pairs - 1, (target_pairs * 56 + 50) // 100))
    travel_eval = max(1, min(target_eval - 1, (target_eval * 56 + 50) // 100))
    out = {"sft": [], "pairs": [], "eval": [], "stats": {"protocol": "dual_domain_v10", "domains": {}}}
    for domain, count, ev in (("travel", travel_n, travel_eval), ("retail", target_pairs - travel_n, target_eval - travel_eval)):
        part = synthesize(seed=seed, target_pairs=count, target_eval=ev, domain=domain,
                          world_kwargs=world_kwargs if domain == "travel" else retail_world_kwargs, max_instances=max_instances)
        winners = {p["seed"] for p in part["pairs"]}
        part["sft"] = [r for r in part["sft"] if r["seed"] in winners]
        if len(part["sft"]) != count:
            raise RuntimeError(f"{domain}: SFT winners and verified pairs disagree")
        for key in ("sft", "pairs", "eval"):
            out[key].extend(part[key])
        out["stats"]["domains"][domain] = {**part["stats"], "sft": len(part["sft"]), "pairs": count, "eval": ev}
    for index, key in enumerate(("sft", "pairs", "eval")):
        random.Random(seed + 90_001 + index).shuffle(out[key])
    out["stats"].update(target_pairs=target_pairs, target_eval=target_eval, target_reached=True,
                        sft=len(out["sft"]), pairs=len(out["pairs"]), eval=len(out["eval"]))
    return out
