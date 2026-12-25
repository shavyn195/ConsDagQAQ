"""Travel 域符号验证器（论文 App.12.2–12.3, p.13）。

verify_travel(plan, profile, K) 的逐行实现：
  - 成本用 KB 真值（db_lookup_key 查价），不用 stated_price；
  - 时间：gap = next.start_time − current.end_time（start − end，非 arrival − departure），
    不足 travel_time 的部分计入 time_severity；
  - pace：pace_deficit = max(0, η − |{i.location}|)；
  - 每条约束归一化：δ_j = min(1, raw_j / τ_j)，τ 见 TAU（Table 8，冻结常数）。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict

from .schema import Plan

# Table 8: Severity normalization constants τ_j (frozen)
TAU = {"cost": 84.0, "time": 38.0, "pace": 1.0}
CONSTRAINTS = ("cost", "time", "pace")


def _minutes(hhmm: str | None) -> int | None:
    if not hhmm:
        return None
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def item_location(item, kb: dict) -> str | None:
    """条目所在城市：航班取到达城市，其余取 KB 中登记的城市。"""
    if item.type == "flight":
        return kb["flights"][item.db_lookup_key]["to"]
    table = {"hotel": "hotels", "restaurant": "restaurants", "activity": "activities"}[item.type]
    return kb[table][item.db_lookup_key]["city"]


@dataclass
class Verdict:
    hard: dict          # {constraint: bool}，True 表示满足
    raw_severity: dict  # {constraint: float}，原始违反量（USD / 分钟 / 城市数）
    delta: dict         # {constraint: float}，归一化严重度 ∈ [0,1]
    delta_v: float      # 论文记号 ΔV：均匀权重下的加权和
    true_cost: float
    feasible: bool      # V_hard(y) = 1
    reasons: list

    def to_json(self):
        return asdict(self)


def _check_item(item, kb: dict, reasons: list) -> bool:
    """db_lookup_key 必须能在 KB 中查到（查不到 = 幻觉实体，直接判硬约束违反）。"""
    table = {"flight": "flights", "hotel": "hotels", "restaurant": "restaurants", "activity": "activities"}.get(item.type)
    if table is None or item.db_lookup_key not in kb[table]:
        reasons.append(f"unknown entity: {item.type}/{item.db_lookup_key}")
        return False
    return True


def verify_travel(plan: Plan, profile: dict, kb: dict, *, severity_mode: str = "raw",
                  active: tuple | None = None, validation: str = "paper") -> Verdict:
    """返回对 plan 的硬约束判决与严重度。

    severity_mode: "raw"        ΔV = Σ_j w_j · raw_j（正文 §5.1 的尺度，λ=0.01 作用在 USD/分钟量级）
                   "normalized" ΔV = Σ_j w_j · min(1, raw_j/τ_j)（附录 12.3 的字面定义）
    active: 参与判决的硬约束集合，默认 cost/time/pace（profile 可关闭某项以改变 |C_hard|）。
    validation: paper 保持 App.12.2 检查范围；robustness 另查日期、非酒店时间和返程，属于增强口径。
    """
    if validation not in ("paper", "robustness", "legacy_sorted_v9"):
        raise ValueError(f"unknown validation profile: {validation}")
    if severity_mode not in ("normalized","raw"):
        raise ValueError("Invalid severity scale")
    active = tuple(profile.get("active", CONSTRAINTS) if active is None else active)
    if not active or not set(active) <= set(CONSTRAINTS) or len(set(active)) != len(active):
        raise ValueError(f"invalid travel active constraints: {active}")
    reasons: list = []
    unknown = 0

    # ---- cost via ground-truth lookup ----
    true_cost = 0.0
    for it in plan.items:
        if _check_item(it, kb, reasons):
            table = {"flight": "flights", "hotel": "hotels", "restaurant": "restaurants", "activity": "activities"}[it.type]
            true_cost += float(kb[table][it.db_lookup_key]["price"])
        else:
            unknown += 1
    # All KB prices and budgets are in dollars with cent precision. Do not create false
    # budget violations at equality through binary summation error.
    if validation != "legacy_sorted_v9":
        true_cost = round(true_cost, 2)
    cost_severity = max(0.0, true_cost - float(profile["budget"]))

    # ---- temporal feasibility: gap = next.start - curr.end ----
    # App.12.2 iterates the emitted adjacent items. Sorting can silently
    # repair reversed visits, or move an untimed hotel between two visits.
    ordered = plan.items
    if validation == "legacy_sorted_v9":
        ordered = sorted(ordered, key=lambda i: (i.day, _minutes(i.start_time) if i.start_time else -1))
    if validation == "robustness":
        ordered = [i for i in ordered if i.start_time is not None and i.end_time is not None]
    time_severity = 0.0
    for c, n in zip(ordered, ordered[1:]):
        if validation == "legacy_sorted_v9" and n.day - c.day > 1:  # 相隔多日的两个条目之间无 transit 约束
            continue
        if c.end_time is None or n.start_time is None:
            continue
        gap = (n.day - c.day) * 1440 + _minutes(n.start_time) - _minutes(c.end_time)
        try:
            lc, ln = item_location(c, kb), item_location(n, kb)
            travel = float(kb["travel_time"][f"{lc}|{ln}"]) if lc != ln else 0.0
        except KeyError:
            travel = 0.0  # 实体未登记已在 cost 段记为 unknown
        time_severity += max(0.0, travel - gap)

    # ---- pace ----（出发地 home 不计为"访问地点"，返程航班只是通勤）
    locs = set()
    for it in plan.items:
        try:
            loc = item_location(it, kb)
        except KeyError:
            continue
        if loc != kb.get("home"):
            locs.add(loc)
    pace_deficit = max(0, int(profile["eta"]) - len(locs))

    raw = {"cost": cost_severity, "time": time_severity, "pace": float(pace_deficit)}
    # ---- 任务完整性与逃逸防护（审计修复：日期超限 / 删时间 / 无返程此前会被误放行）----
    days = profile.get("days")
    dates_ok = days is None or all(1 <= it.day <= int(days) for it in plan.items)
    if validation == "robustness" and not dates_ok:
        reasons.append(f"day out of travel window (1..{days})")
    has_return = any(it.type == "flight" and it.db_lookup_key in kb.get("flights", {})
                     and kb["flights"][it.db_lookup_key].get("to") == kb.get("home") for it in plan.items)
    if validation == "robustness" and not has_return:
        reasons.append("no return flight to home")
    # flight/activity/restaurant 参与时间检查，缺时间视为时间约束失败（hotel 的时间为可选字段）
    missing_times = [it for it in plan.items if it.type != "hotel" and (it.start_time is None or it.end_time is None)]
    if validation == "robustness" and missing_times:
        reasons.append(f"{len(missing_times)} timed items missing start/end")
    reversed_events = any(_minutes(i.end_time) < _minutes(i.start_time)
                          for i in ordered if i.start_time is not None and i.end_time is not None)
    if validation == "robustness" and reversed_events:
        reasons.append("event ends before it starts")
    hard = {"cost": cost_severity == 0 and unknown == 0,
            "time": time_severity == 0 and (validation != "robustness" or (dates_ok and has_return and not missing_times and not reversed_events)),
            "pace": pace_deficit == 0}
    delta = {k: min(1.0, raw[k] / TAU[k]) for k in CONSTRAINTS}
    weights = {k: (1.0 / len(active) if k in active else 0.0) for k in CONSTRAINTS}
    if severity_mode == "normalized":
        delta_v = sum(weights[k] * delta[k] for k in CONSTRAINTS)
    else:
        delta_v = sum(weights[k] * raw[k] for k in CONSTRAINTS)
    return Verdict(hard=hard, raw_severity=raw, delta=delta, delta_v=float(delta_v), true_cost=float(true_cost),
                   feasible=not unknown and all(hard[k] for k in active), reasons=reasons)


def soft_score(plan: Plan, prefs: list[str], kb: dict) -> float:
    """S_attr(y, Λ) = |{v ∈ I_y : Attrs(v) ∩ Λ ≠ ∅}| / |I_y|（论文 p.4）。"""
    if not prefs or not plan.items:
        return 0.0
    hit = 0
    for it in plan.items:
        table = {"flight": "flights", "hotel": "hotels", "restaurant": "restaurants", "activity": "activities"}.get(it.type)
        ent = kb[table].get(it.db_lookup_key) if table else None
        if ent and set(ent.get("attrs", [])) & set(prefs):
            hit += 1
    return hit / len(plan.items)
