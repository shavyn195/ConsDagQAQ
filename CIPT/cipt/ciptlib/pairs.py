"""CIPT proposal §2.2 paired interventions, bounded_edits_v5.

Enumerate no-op and up to two edits, select by Eq.3 feasibility/minimality,
and recheck strict reversals (forbid/must-use/ordering) or necessity reversals
(budget/deadline/data-policy tightening). General DAG/approval
semantics remain outside this bounded workflow implementation.
"""
from __future__ import annotations

import random
import json
import itertools

from .world import STAGES, execute, feasible, make_world, render_constraints, world_summary

PROTOCOL = "bounded_edits_v5"
INTERVENTIONS = ("forbid_swap", "must_use_swap", "ordering_swap", "budget_tighten", "deadline_tighten", "data_policy_tighten")


def _base(fixed: dict) -> list[str]:
    """no-op 基线（gold 工作流）：每阶段用 fixed 选定的变体。"""
    return [f"{st}_{fixed.get(st, 'a')}" for st in STAGES]


def _candidate_pool(world: dict, fixed: dict) -> tuple[list[tuple[list[str], int]], int]:
    """§2.2 candidate pool: no-op + stage replacements/audit insertion up to d=2.
    功能失败的候选不进池；返回 (候选池, 被剔除的功能失败候选数)。"""
    base = _base(fixed)
    if "release" in world:
        from .release import candidates
        return candidates(world,base)
    cands = []
    for d in range(3):
        for indices in itertools.combinations(range(len(STAGES)), d):
            v = list(base)
            for i in indices:
                st = STAGES[i]
                v[i] = f"{st}_{'b' if fixed.get(st, 'a') == 'a' else 'a'}"
            cands.append((v, d))
            if d < 2:
                for i in _analyze_positions(v):
                    cands.append((v[:i] + ["audit"] + v[i:], d + 1))
    pool, dropped = [], 0
    for g, d in cands:
        if execute(world, g):
            pool.append((g, d))
        else:
            dropped += 1
    return pool, dropped


def _analyze_positions(base: list[str]) -> list[int]:
    """audit 的候选插入位置：analyze 之前 / 之后（两个单编辑）。"""
    i = next(k for k, n in enumerate(base) if n.startswith("analyze"))
    return [i, i + 1]


def _common_constraints(world: dict, pool: list[tuple[list[str], int]]) -> list[dict]:
    """a、b（以及全部候选）都满足的干扰约束（预算、截止时间、角色/数据策略），让 compiler 不能靠单条约束蒙对。"""
    cost = max(sum(world["tools"][n].cost for n in g) for g, _ in pool)
    dur = max(sum(world["tools"][n].duration for n in g) for g, _ in pool)
    levels = {world["tools"][n].data_level for g, _ in pool for n in g}
    return [{"type": "budget", "value": round(cost + 15, 1)}, {"type": "deadline", "value": dur + 40},
            {"type": "data_policy", "level": "confidential" if "confidential" in levels else "internal"}]


def optimal_workflows(pool, world, constraints):
    """All distinct feasible minimum-cost workflows. Never label tied peers as negatives."""
    eligible = [(d, tuple(g)) for g,d in pool if feasible(world,g,constraints)]
    if not eligible:
        return []
    minimum = min(d for d,_ in eligible)
    return [(list(g), minimum) for g in sorted({g for d,g in eligible if d == minimum})]


def _rank(pool, world, constraints):
    winners = optimal_workflows(pool, world, constraints)
    return winners[0] if winners else None


def _stage_of(tool: str) -> tuple[str, str]:
    """把工具实例 id（如 ingest_b / analyze_a）拆成 (stage, variant tag)。"""
    if "_" in tool:
        stage, tag = tool.rsplit("_", 1)
        if tag in ("a", "b"):
            return stage, tag
    return tool, ""


def _request(constraints: list[dict], *, explicit: bool, rng: random.Random, restricted_budget: bool = False,
             restricted_type: str | None = None) -> str:
    """显式请求逐条自然语言给出约束（含精确数值/工具）；隐式请求不出现数字与工具实例 id，
    改用目录属性（更便宜更慢 / 更贵更快、阶段名、可选步骤）与工作区 policy 指称，保证可从 (x,w) 恢复。"""
    if explicit:
        parts = []
        for c in constraints:
            t = c["type"]
            if t == "budget":
                parts.append(rng.choice([f"the total cost must stay at or below ${c['value']:g}",
                                         f"do not spend more than ${c['value']:g} in total"]))
            elif t == "deadline":
                parts.append(rng.choice([f"the whole workflow must finish within {c['value']} minutes",
                                         f"keep the total duration at or below {c['value']} minutes"]))
            elif t == "forbid":
                parts.append(rng.choice([f"the {c['tool']} tool is forbidden", f"do not use the {c['tool']} tool"]))
            elif t == "must_use":
                parts.append(rng.choice([f"you must use the {c['tool']} tool", f"the {c['tool']} tool has to be included"]))
            elif t == "ordering":
                parts.append(f"{c['first']} must run before {c['second']}")
            elif t == "data_policy":
                parts.append(f"no tool may touch data classified above {c['level']}")
            elif t == "role":
                parts.append(f"every tool must be usable by the {c['value']} role")
        return "Please set up the reporting workflow under these rules: " + "; ".join(parts) + "."
    parts = []
    for c in constraints:
        t = c["type"]
        if t in ("forbid", "must_use"):
            stage, tag = _stage_of(c["tool"])
            prop = {"a": "cheaper, slower", "b": "pricier, faster"}.get(tag)
            if prop:
                if t == "forbid":
                    parts.append(rng.choice([f"stay away from the {prop} option in the {stage} stage",
                                             f"do not pick the {prop} option in the {stage} stage"]))
                else:
                    parts.append(rng.choice([f"make sure the {prop} option in the {stage} stage is used",
                                             f"rely on the {prop} option in the {stage} stage"]))
            else:
                parts.append("do not use the optional extra verification step" if t == "forbid"
                             else "include the optional extra verification step")
        elif t == "ordering":
            if c["second"] == "audit":
                _, tag = _stage_of(c["first"])
                prop = {"a": "cheaper, slower", "b": "pricier, faster"}.get(tag)
                parts.append(f"finish the {prop} analysis option before the optional extra verification step")
            elif c["first"] == "audit":
                _, tag = _stage_of(c["second"])
                prop = {"a": "cheaper, slower", "b": "pricier, faster"}.get(tag)
                parts.append(f"run the optional extra verification step before the {prop} analysis option")
            else:
                f0, _ = _stage_of(c["first"])
                f1, _ = _stage_of(c["second"])
                parts.append(f"run the {f0} stage before the {f1} stage")
        elif t == "budget":
            parts.append("use the restricted budget listed in workspace policy options" if restricted_budget else
                         rng.choice(["follow the workspace budget policy", "stay within the workspace budget policy"]))
        elif t == "deadline":
            parts.append("use the restricted deadline listed in workspace policy options" if restricted_type == "deadline" else
                         rng.choice(["follow the workspace deadline policy", "meet the workspace deadline policy"]))
        elif t == "data_policy":
            parts.append("use the restricted data policy listed in workspace policy options" if restricted_type == "data_policy" else
                         rng.choice(["follow the workspace data-handling policy", "stick to the workspace data-handling policy"]))
        elif t == "role":
            parts.append("follow the workspace role policy")
    return "Please set up the reporting workflow. " + "; ".join(parts) + "."


def build_pair(seed: int, intervention_kind: str | None = None, *, proposal: list[str] | None = None) -> dict | None:
    """构造 strict feasibility 或 necessity 配对：C_0/C_1 下按 Eq.3 各取最优 → (a, b)。
    任何条件不成立返回 {"discard": 原因}（计入丢弃统计）。"""
    rng = random.Random(seed)
    world = make_world(seed)
    fixed = {st: rng.choice(["a", "b"]) for st in STAGES}
    if proposal is not None:
        if len(proposal) != len(STAGES) or any(n not in (f"{st}_a", f"{st}_b") for n, st in zip(proposal, STAGES)):
            raise ValueError("Expected a typed one-tool-per-stage proposal")
        if not execute(world, proposal):
            raise ValueError("Proposal is not executable")
        fixed = {stage: name[-1] for stage, name in zip(STAGES, proposal)}
    kind = rng.choice(INTERVENTIONS)
    if intervention_kind is not None:
        if intervention_kind not in INTERVENTIONS:
            raise ValueError(intervention_kind)
        kind = intervention_kind
    pool, func_drops = _candidate_pool(world, fixed)
    if not pool:
        return {"discard": "functional_failure", "kind": kind}
    base = next((g for g, d in pool if d == 0), None)
    # ---- 干预约束：单约束干预（列表最后一条），C_1 与 C_0 共享其余全部 ----
    if kind in ("forbid_swap", "must_use_swap"):
        stage = rng.choice(STAGES)
        base_t = f"{stage}_{fixed.get(stage, 'a')}"
        alt_t = f"{stage}_{'b' if fixed.get(stage, 'a') == 'a' else 'a'}"
        before, after = ({"type": "forbid", "tool": base_t}, {"type": "forbid", "tool": alt_t}) if kind == "forbid_swap" \
            else ({"type": "must_use", "tool": alt_t}, {"type": "must_use", "tool": base_t})
        common = _common_constraints(world, pool)
    elif kind == "ordering_swap":  # audit 与 analyze 无数据依赖，可交换；must_use audit 防止 no-op 恒可行（ordering 在缺项时通过）
        ana = next(n for n in base if n.startswith("analyze"))
        before, after = {"type": "ordering", "first": ana, "second": "audit"}, {"type": "ordering", "first": "audit", "second": ana}
        common = _common_constraints(world, pool) + [{"type": "must_use", "tool": "audit"}]
    elif kind in ("budget_tighten", "deadline_tighten"):
        ctype = "budget" if kind == "budget_tighten" else "deadline"
        values = {n: (t.cost if ctype == "budget" else t.duration) for n, t in world["tools"].items()}
        base_cost = sum(values[n] for n in base)
        old, new = ("b", "a") if ctype == "budget" else ("a", "b")
        savings = sorted([values[f"{st}_{old}"] - values[f"{st}_{new}"] for st in STAGES if fixed.get(st) == old], reverse=True)
        if not savings:  # fixed 全 a：baseline 已是最便宜链，收紧后无可行修复
            return {"discard": "no_tighten", "kind": kind}
        # Half of eligible numeric tightenings require two edits, rather than
        # merely allowing d=2 in an executor that never sees multi-edit targets.
        reduction = savings[0] + savings[1] / 2 if len(savings) > 1 and rng.random() < .5 else savings[0] / 2
        tight = round(base_cost - max(reduction, .05), 2)
        before = {"type": ctype, "value": round(base_cost + 15, 1)}
        after = {"type": ctype, "value": tight}
        common = [c for c in _common_constraints(world, pool) if c["type"] != ctype]
    else:
        before = {"type": "data_policy", "level": "confidential"}
        after = {"type": "data_policy", "level": "internal"}
        common = [c for c in _common_constraints(world, pool) if c["type"] != "data_policy"]
    # 提案 §2.1：任务世界 w 含可信 policy 规范；把共享约束写入 catalog，隐式请求才能从 (x,w) 恢复精确参数。
    # budget_tighten 的 policy 记 C_0 基线；C_1 引用具名 restricted_budget 选项，只有请求该选项时才启用。
    world["policy"] = {c["type"]: (c["value"] if "value" in c else c["level"])
                       for c in (common + ([before] if kind.endswith("_tighten") else []))
                       if c["type"] in ("budget", "deadline", "data_policy")}
    world["policy_options"] = {"restricted_" + after["type"]: after.get("value", after.get("level"))} if kind.endswith("_tighten") else {}
    c_0, c_1 = common + [before], common + [after]
    # ---- Eq.3 排序：两组约束下各自的最优候选 ----
    left, right = [optimal_workflows(pool, world, cs) for cs in (c_0,c_1)]
    if not left or not right:
        return {"discard": "functional_failure", "kind": kind}
    a, d_a = left[0]
    b, d_b = right[0]
    if a == b:
        return {"discard": "no_reversal", "kind": kind}
    # ---- 执行器复验 Eq.4 的四个条件（necessity 型放宽第二条：repair 在 C_0 下本就可行，见文件头）----
    strict_conds = (feasible(world, a, c_0), not feasible(world, b, c_0), feasible(world, b, c_1), not feasible(world, a, c_1))
    necessity_conds = (feasible(world, a, c_0), feasible(world, b, c_0), feasible(world, b, c_1), not feasible(world, a, c_1))
    conds = necessity_conds if kind.endswith("_tighten") else strict_conds
    if not all(conds):
        return {"discard": "no_reversal", "kind": kind}
    # necessity 标签（proposal §2.2）：C_1 最优修复 b 在 C_0（无干预约束）下也可行 → 引入约束只是使其成为必要；
    # strict feasibility 型（forbid/must_use/ordering）的 b 在 C_0 下不可行，两池由此区分（§2.3 分池加权的前提）
    necessity = feasible(world, b, c_0)
    return {"id": f"cipt_{seed}", "protocol": PROTOCOL, "seed": seed, "kind": kind,
            "reversal": "necessity" if kind.endswith("_tighten") else "strict_feasibility",
            "necessity": bool(necessity), "functional_drops": func_drops,
            "optimal_counts": [len(left),len(right)],
            "world": {"tools": {k: v.__dict__ for k, v in world["tools"].items()}, "goal": world["goal"],
                      "policy": world["policy"], "policy_options": world["policy_options"]},
            "a": a, "b": b, "baseline": base, "d_a": d_a, "d_b": d_b, "c_0": c_0, "c_1": c_1,
            "intervention": {"index": len(c_0) - 1, "before": before, "after": after},
            "request_0_explicit": _request(c_0, explicit=True, rng=rng), "request_1_explicit": _request(c_1, explicit=True, rng=rng),
            "request_0_implicit": _request(c_0, explicit=False, rng=rng),
            "request_N": "Please set up the reporting workflow.",
            "request_1_implicit": _request(c_1, explicit=False, rng=rng, restricted_budget=kind == "budget_tighten",
                                            restricted_type=after["type"] if kind.endswith("_tighten") else None)}


def synthesize(n: int, seed: int = 0) -> dict:
    """Equal retained quotas across six interventions; certify rather than relabel.

    Round-robin accepted kinds keeps both the positional 20% holdout and train
    balanced. Difficult data-policy worlds are resampled, never duplicated.
    """
    if n < 1:
        raise ValueError("n must be positive")
    pairs, discards, kinds = [], {}, {}
    s = seed
    while len(pairs) < n and s < seed + 100 * n:
        r = build_pair(s, INTERVENTIONS[len(pairs) % len(INTERVENTIONS)])
        s += 1
        if "discard" in r:
            discards[r["discard"]] = discards.get(r["discard"], 0) + 1
            continue
        pairs.append(r)
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    if len(pairs) != n:
        raise RuntimeError(f"Unable to certify {n} balanced pairs; kept {len(pairs)}")
    total = len(pairs) + sum(discards.values())
    return {"pairs": pairs, "stats": {"kept": len(pairs), "sampling": "equal_retained_quotas_v1", "discarded": discards, "discard_rate": round(sum(discards.values()) / max(1, total), 4),
                                      "by_kind": kinds, "necessity_true": sum(p["necessity"] for p in pairs)}}


def load_world(rec: dict) -> dict:
    from .world import Tool
    extra = {"release":rec["world"]["release"]} if "release" in rec["world"] else {}
    return {**extra, "tools": {k: Tool(**v) for k, v in rec["world"]["tools"].items()}, "initial": {}, "goal": rec["world"]["goal"],
            "policy": rec["world"].get("policy"), "policy_options": rec["world"].get("policy_options", {})}


def planner_context(rec: dict, which: str, request: str, constraints: list[dict] | None = None) -> str:
    """Canonical-only z=(g,w,G0,C): raw wording is compiler-only, preventing an oracle bypass.

    Proposal §2.3 permits omitting invariance for this interface. which/request remain
    compatibility arguments; neither may reveal gold constraints in predicted mode.
    """
    from .edits import baseline_nodes
    cs = constraints if constraints is not None else rec[f"c_{which}"]
    insertion = ('Insert approve or sanitize immediately before delivery in execution order. '
                 'Example: [{"op":"insert","node":"approve","tool":"approve","before":"n4"}]. '
                 if "release" in rec["world"] else
                 'Insert optional audit: [{"op":"insert","node":"audit","tool":"audit","before":"n2"}]. ')
    return (f"=== TOOL CATALOG ===\n{world_summary(load_world(rec), include_policy_options=False)}\n=== GOAL ===\n{rec['world']['goal']}\n"
            f"=== BASELINE G0 ===\n{json.dumps(baseline_nodes(rec['baseline']), sort_keys=True)}\n"
            f"=== COMPILED CONSTRAINTS ===\n{render_constraints(cs)}\n"
            'Output only a JSON edit list (at most two edits). No change: []. '
            'Replace: [{"op":"replace","node":"n0","tool":"ingest_b"}]. '
            f"{insertion}"
            'Use G0 node IDs. Preserve stage types, functional preconditions and all constraints.')


def compiler_context(rec: dict, request: str) -> str:
    extra = ("For release use type=release, recipient=staff or partner, clearance=internal or confidential, "
             "and approval=true or false. " if "release" in rec["world"] else "")
    return (extra + f"=== TOOL CATALOG ===\n{world_summary(load_world(rec))}\n=== USER REQUEST ===\n{request}\n"
            "Compile the request into a JSON list of constraints "
            'in clause order. Each object must have type, parameters, scope="workflow" '
            'and evidence (zero-based index of its semicolon-separated request clause). '
            'Return [] if the request contains no constraints.')
