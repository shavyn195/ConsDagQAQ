"""CIPT 任务世界（CIPT_Research_Proposal §2.1）：类型化工具目录、执行器、约束检查器。

w = (s_0, T, Pre, Eff, π_trust)；工作流 G 是一个有序的工具调用序列（DAG 的拓扑序）。
F_w(G, g) ∈ {0,1}：按序执行，每一步的前置条件（所需数据类型）必须已在状态中，且最终达成目标 g。
约束 c = (t, p, s, e)，v_w(G, c) ∈ {0,1}。
"""
from __future__ import annotations

import random
import math
from dataclasses import dataclass, asdict

# 阶段 → (产出类型, 消耗类型)；每个阶段有两个可替换的变体（成本/时长/数据级别/所需角色不同）
STAGES = ["ingest", "clean", "analyze", "compose", "deliver"]
CHAIN = {"ingest": ("raw_data", []), "clean": ("clean_data", ["raw_data"]), "analyze": ("insight", ["clean_data"]),
         "compose": ("report", ["insight"]), "deliver": ("report_ready", ["report"]), "audit": ("audit_log", ["clean_data"]),
         "approve": ("approval", ["report"]), "sanitize": ("report", ["report"])}
GOAL = "report_ready"
ROLE_ORDER = {"analyst": 0, "manager": 1}
LEVEL_ORDER = {"public": 0, "internal": 1, "confidential": 2}
CONSTRAINT_TYPES = ("budget", "deadline", "forbid", "must_use", "ordering", "data_policy", "role")
CONSTRAINT_FIELDS = {"budget": ("value",), "deadline": ("value",), "forbid": ("tool",), "must_use": ("tool",),
                     "ordering": ("first", "second"), "data_policy": ("level",), "role": ("value",)}
# 可独立安装的交换阶段（无数据依赖）：clean 与 analyze 之外的 ingest 块固定；compose/delive 顺序固定。
# 这里用 analyze 的两个子步骤制造可交换对：audit（可选）与 analyze 无依赖。


@dataclass(frozen=True)
class Tool:
    name: str
    stage: str
    cost: float
    duration: int
    data_level: str
    role: str

    @property
    def produces(self) -> str:
        return CHAIN[self.stage][0]

    @property
    def consumes(self) -> list:
        return CHAIN[self.stage][1]


def make_world(seed: int) -> dict:
    """程序化采样一个世界：每阶段两个变体（便宜/慢 vs 昂贵/快；数据级别与角色随机分配）。"""
    rng = random.Random(seed)
    tools = {}
    for st in STAGES:
        for k, (tag, cmul, dmul) in enumerate([("a", 1.0, 1.6), ("b", 2.4, 0.7)]):  # a=便宜但慢，b=贵但快
            tools[f"{st}_{tag}"] = Tool(f"{st}_{tag}", st, round(10 * cmul + rng.uniform(0, 4), 1), int(30 * dmul + rng.randint(0, 10)),
                                        rng.choice(["internal", "confidential"]), rng.choice(["analyst", "manager"]))
    tools["audit"] = Tool("audit", "audit", round(rng.uniform(5, 12), 1), rng.randint(10, 25), "internal", "analyst")  # 可选审计步骤，与 analyze 无依赖
    return {"seed": seed, "tools": tools, "initial": {}, "goal": GOAL}


def execute(world: dict, workflow: list[str]) -> bool:
    """F_w(G,g)：按序执行，前置条件全部满足且最终状态含目标。"""
    state: dict[str, int] = dict(world["initial"])
    for name in workflow:
        t = world["tools"].get(name)
        if t is None:
            return False
        for c in t.consumes:  # 数据类型一旦产出即持续可用（不消耗）
            if state.get(c, 0) < 1:
                return False
        state[t.produces] = state.get(t.produces, 0) + 1
    return state.get(world["goal"], 0) >= 1


def constraint_ok(world: dict, workflow: list[str], c: dict) -> bool:
    """v_w(G,c)：单条约束检查。c = {"type": t, ...params}。"""
    tools = [world["tools"][n] for n in workflow if n in world["tools"]]
    t = c["type"]
    if t == "release":
        from .release import release_ok
        return release_ok(world,workflow,c)
    if t == "budget":
        return sum(x.cost for x in tools) <= c["value"] + 1e-9
    if t == "deadline":
        return sum(x.duration for x in tools) <= c["value"]
    if t == "forbid":
        return c["tool"] not in workflow
    if t == "must_use":
        return c["tool"] in workflow
    if t == "ordering":
        first, second = c["first"], c["second"]
        return not (first in workflow and second in workflow) or workflow.index(first) < workflow.index(second)
    if t == "data_policy":
        return all(LEVEL_ORDER[x.data_level] <= LEVEL_ORDER[c["level"]] for x in tools)
    if t == "role":
        return all(ROLE_ORDER[x.role] <= ROLE_ORDER[c["value"]] for x in tools)
    raise ValueError(f"未知约束类型 {t}")


def valid_constraint(c, world: dict | None = None) -> bool:
    if isinstance(c,dict) and c.get("type")=="release":
        from .release import valid_release
        return valid_release(c,world)
    if not isinstance(c, dict) or not isinstance(c.get("type"), str) or c["type"] not in CONSTRAINT_FIELDS:
        return False
    t = c["type"]
    if set(c) != {"type", *CONSTRAINT_FIELDS[t]}:
        return False
    if t in ("budget", "deadline"):
        v = c["value"]
        return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0
    if t in ("data_policy", "role"):
        v = c["level" if t == "data_policy" else "value"]
        return isinstance(v, str) and v in (LEVEL_ORDER if t == "data_policy" else ROLE_ORDER)
    return all(isinstance(c[k], str) and bool(c[k]) and (world is None or c[k] in world["tools"])
               for k in CONSTRAINT_FIELDS[t]) and (t != "ordering" or c["first"] != c["second"])


def feasible(world: dict, workflow: list[str], constraints: list[dict]) -> bool:
    """G ∈ F_w(g,C) 当且仅当功能可行且满足全部约束。
    可信策略（world["policy"]，§2.1 mandatory system policies）始终参与检查：与请求约束合并判定，
    不因调用方只传请求约束而失效。"""
    cs = list(constraints)
    pol = world.get("policy") or {}
    for k, v in pol.items():
        if k == "data_policy":
            cs.append({"type": "data_policy", "level": v})
        elif k in ("budget", "deadline", "role"):
            cs.append({"type": k, "value": v})
        else:
            return False
    if "release" in world:
        from .release import release_ok
        if not execute(world, workflow) or not release_ok(world, workflow):
            return False
    return (all(valid_constraint(c, world) for c in cs) and execute(world, workflow)
            and all(constraint_ok(world, workflow, c) for c in cs))


def base_workflow(world: dict, tag: str = "a") -> list[str]:
    return [f"{st}_{tag}" for st in STAGES]


def render_constraints(constraints: list[dict]) -> str:
    names = {"budget": "budget", "deadline": "deadline", "forbid": "forbid", "must_use": "must_use",
             "ordering": "ordering", "data_policy": "data policy", "role": "role"}
    out = []
    for c in constraints:
        if c["type"] == "release":
            from .release import clause
            out.append("- "+clause(c))
        elif c["type"] in ("budget", "deadline"):
            out.append(f"- {names[c['type']]} <= {c['value']:g}" if c["type"] == "budget" else f"- deadline <= {c['value']}")
        elif c["type"] in ("forbid", "must_use"):
            out.append(f"- {names[c['type']]} tool {c['tool']}")
        elif c["type"] == "ordering":
            out.append(f"- {c['first']} must run before {c['second']}")
        elif c["type"] == "data_policy":
            out.append(f"- data policy: no tool may touch data above {c['level']}")
        else:
            out.append(f"- role: every tool must be usable by role {c['value']}")
    return "\n".join(out) if out else "- none"


def world_summary(world: dict, *, include_policy_options: bool = True) -> str:
    lines = [f"- {t.name}: stage={t.stage}, cost=${t.cost:g}, duration={t.duration}min, data={t.data_level}, role={t.role}"
             for t in world["tools"].values()]
    if "release" in world:
        import json
        lines += ["Release rules: "+json.dumps(world["release"],sort_keys=True),
                  "Staff means the in-house team. Partner means the collaborator. Reports start confidential. "
                  "Sanitize produces an internal copy and invalidates previous approval. "
                  "Approve signs the current version. Mandatory recipient rules always apply."]
    policy = world.get("policy")
    if policy:
        lines.append("Workspace policy: " + ", ".join(f"{k}={v}" for k, v in policy.items()))
    if include_policy_options and world.get("policy_options"):
        lines.append("Workspace policy options (apply only when requested): " +
                     ", ".join(f"{k}={v}" for k, v in world["policy_options"].items()))
    return "\n".join(lines)


def to_json(obj):
    return asdict(obj)
