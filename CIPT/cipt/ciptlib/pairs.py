"""配对干预数据构造（CIPT_Research_Proposal §2.2，Eq.3–4）。

对同一工作流基线、同一目标，构造一对编辑脚本 (a, b) 与两组约束 (C_0, C_1)，C_1 由 C_0 做单约束干预得到：
    G_a ∈ F(C_0), G_b ∉ F(C_0), G_b ∈ F(C_1), G_a ∉ F(C_1)     （严格可行性反转，Eq.4）
所有条件都由执行器 + 约束检查器重新验证；不满足的"假反事实"直接丢弃并统计丢弃率。
"""
from __future__ import annotations

import json
import random

from .world import STAGES, base_workflow, constraint_ok, execute, feasible, make_world, render_constraints, world_summary

INTERVENTIONS = ("forbid_swap", "must_use_swap", "ordering_swap")


def _tags(rng: random.Random, fixed: dict) -> list[str]:
    return [fixed.get(st, "a") for st in STAGES]


def _workflow(world, fixed: dict, k_stage: str, tag: str) -> list[str]:
    tags = {st: fixed.get(st, "a") for st in STAGES}
    tags[k_stage] = tag
    return [f"{st}_{tags[st]}" for st in STAGES]


def _common_constraints(world: dict, a: list[str], b: list[str]) -> list[dict]:
    """a、b 都满足的干扰约束（预算、截止时间、角色/数据策略），让 compiler 不能靠单条约束蒙对。"""
    tools_a = [world["tools"][n] for n in a]
    tools_b = [world["tools"][n] for n in b]
    cost = max(sum(t.cost for t in tools_a), sum(t.cost for t in tools_b))
    dur = max(sum(t.duration for t in tools_a), sum(t.duration for t in tools_b))
    cs = [{"type": "budget", "value": round(cost + 15, 1)}, {"type": "deadline", "value": dur + 40}]
    levels = {t.data_level for t in tools_a + tools_b}
    cs.append({"type": "data_policy", "level": "confidential" if "confidential" in levels else "internal"})
    return cs


def _request(constraints: list[dict], *, explicit: bool, rng: random.Random) -> str:
    """显式请求逐条给出约束；隐式请求只做模糊转述（不出现数字与工具名）。"""
    if explicit:
        return "Build the reporting workflow under these rules:\n" + render_constraints(constraints)
    parts = []
    for c in constraints:
        if c["type"] == "forbid":
            parts.append(rng.choice(["keep it away from the " + c["tool"] + " route", "do not go through " + c["tool"]]))
        elif c["type"] == "must_use":
            parts.append(rng.choice(["make sure the " + c["tool"] + " step is in there", "the pipeline should rely on " + c["tool"]]))
        elif c["type"] == "ordering":
            parts.append(f"run {c['first']} ahead of {c['second']}")
        elif c["type"] == "budget":
            parts.append(rng.choice(["keep the spend modest", "don't burn the whole budget"]))
        elif c["type"] == "deadline":
            parts.append(rng.choice(["finish reasonably fast", "no need to rush but keep it tight"]))
        elif c["type"] == "data_policy":
            parts.append(rng.choice(["confidential data is fine", "stay within internal data only"]) if c["level"] == "confidential" else "avoid confidential data")
    return "Please set up the reporting workflow. " + "; ".join(parts) + "."


def build_pair(seed: int) -> dict | None:
    """构造一个严格反转的配对样本；任何条件不成立返回 None（计入丢弃统计）。"""
    rng = random.Random(seed)
    world = make_world(seed)
    fixed = {st: rng.choice(["a", "b"]) for st in STAGES if st != "analyze"}
    kind = rng.choice(INTERVENTIONS)
    # ---- 构造 a / b ----
    if kind in ("forbid_swap", "must_use_swap"):
        stage = rng.choice(["ingest", "clean", "analyze", "compose", "deliver"])
        a = _workflow(world, fixed, stage, "a")
        b = _workflow(world, fixed, stage, "b")
        ta, tb = f"{stage}_a", f"{stage}_b"
        if kind == "forbid_swap":
            before, after = {"type": "forbid", "tool": tb}, {"type": "forbid", "tool": ta}
        else:
            before, after = {"type": "must_use", "tool": ta}, {"type": "must_use", "tool": tb}
    else:  # ordering_swap：audit 与 analyze 无数据依赖，可交换
        a = _workflow(world, fixed, "analyze", "a")
        b = list(a)
        i = b.index("analyze_a")
        a = a[:i] + ["audit"] + a[i:]          # audit 在 analyze 之前
        b.insert(i + 1, "audit")                # audit 在 analyze 之后
        before = {"type": "ordering", "first": "audit", "second": "analyze_a"}
        after = {"type": "ordering", "first": "analyze_a", "second": "audit"}
    common = _common_constraints(world, a, b)
    c_0 = common + [before]
    c_1 = common + [after]
    # ---- 执行器验证 Eq.4 的四个条件 ----
    if not (execute(world, a) and execute(world, b)):
        return {"discard": "functional_failure", "kind": kind}
    conds = (feasible(world, a, c_0), not feasible(world, b, c_0), feasible(world, b, c_1), not feasible(world, a, c_1))
    if not all(conds):
        return {"discard": "no_reversal", "kind": kind}
    necessity = feasible(world, a, c_1[:-1])  # 去掉干预约束后原图是否重新可行（必要性反转）
    return {"id": f"cipt_{seed}", "seed": seed, "kind": kind, "necessity": bool(necessity),
            "world": {"tools": {k: v.__dict__ for k, v in world["tools"].items()}, "goal": world["goal"]},
            "a": a, "b": b, "c_0": c_0, "c_1": c_1,
            "intervention": {"index": len(c_0) - 1, "before": before, "after": after},
            "request_0_explicit": _request(c_0, explicit=True, rng=rng), "request_1_explicit": _request(c_1, explicit=True, rng=rng),
            "request_0_implicit": _request(c_0, explicit=False, rng=rng), "request_1_implicit": _request(c_1, explicit=False, rng=rng)}


def synthesize(n: int, seed: int = 0) -> dict:
    pairs, discards, kinds = [], {}, {}
    s = seed
    while len(pairs) < n and s < seed + 10 * n:
        r = build_pair(s)
        s += 1
        if "discard" in r:
            discards[r["discard"]] = discards.get(r["discard"], 0) + 1
            continue
        pairs.append(r)
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    total = len(pairs) + sum(discards.values())
    return {"pairs": pairs, "stats": {"kept": len(pairs), "discarded": discards, "discard_rate": round(sum(discards.values()) / max(1, total), 4),
                                      "by_kind": kinds, "necessity_true": sum(p["necessity"] for p in pairs)}}


def load_world(rec: dict) -> dict:
    from .world import Tool
    return {"tools": {k: Tool(**v) for k, v in rec["world"]["tools"].items()}, "initial": {}, "goal": rec["world"]["goal"]}


def planner_context(rec: dict, which: str, request: str, constraints: list[dict] | None = None) -> str:
    """z = (x, w, C)：请求 + 世界摘要 + compiler 输出的约束 + 两个候选编辑脚本。"""
    cs = constraints if constraints is not None else rec[f"c_{which}"]
    return (f"=== TOOL CATALOG ===\n{world_summary(load_world(rec))}\n=== USER REQUEST ===\n{request}\n"
            f"=== COMPILED CONSTRAINTS ===\n{render_constraints(cs)}\n"
            f"=== CANDIDATE EDIT SCRIPTS ===\nOption 1: {json.dumps(rec['a'])}\nOption 2: {json.dumps(rec['b'])}\n"
            "Which edit script should the planner adopt? Output the chosen workflow as a JSON list of tool names.")


def compiler_context(rec: dict, request: str) -> str:
    return (f"=== TOOL CATALOG ===\n{world_summary(load_world(rec))}\n=== USER REQUEST ===\n{request}\n"
            "Compile the request into a JSON list of constraints "
            '({"type": ..., ...}).')
