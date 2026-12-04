"""Counterfactual action credit for coupled budget and deadline constraints."""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

from trust_env import check, execute, normalize_constraint, plan_change_count


def _excess(task, plan, constraint):
    norm = normalize_constraint(constraint, task)
    if norm is None or norm["type"] not in ("budget", "deadline"):
        return 0.0
    trace = execute(task, plan)
    if not trace["valid"] or not trace["completed"]:
        return 0.0
    if norm["type"] == "budget":
        observed, limit = trace["cost"], norm["limit"]
    else:
        observed, limit = trace["minutes"], norm["minutes"]
    return max(0.0, observed - limit) / max(abs(limit), 1.0)


def counterfactual_responsibility(task, plan, constraints):
    """Share a global violation among stage choices whose substitution lowers it.

    Each stage score is the mean normalized excess reduction over its feasible
    one-tool substitutions. Scores are normalized across responsible stages.
    Previously satisfied constraints must stay satisfied in each substitution.
    This is a diagnostic attribution, not a causal or joint-optimality guarantee.
    """
    if not plan:
        return {}
    try:
        plan_change_count(task, plan)
    except (TypeError, ValueError):
        return {}
    trace = execute(task, plan)
    if not trace["valid"] or not trace["completed"]:
        return {}
    original_violations = set(check(task, plan, constraints)["violations"])

    result = {}
    for constraint_index, constraint in enumerate(constraints):
        norm = normalize_constraint(constraint, task)
        if norm is None or norm["type"] not in ("budget", "deadline"):
            continue
        base = _excess(task, plan, constraint)
        if base <= 0:
            continue

        stage_scores = []
        for stage_index, stage in enumerate(task["stages"]):
            selected = [role for role in stage["alternatives"] if role in plan]
            if len(selected) != 1:
                continue
            role = selected[0]
            position = plan.index(role)
            reductions = []
            for alternative in stage["alternatives"]:
                if alternative == role:
                    continue
                candidate = list(plan)
                candidate[position] = alternative
                try:
                    plan_change_count(task, candidate)
                except (TypeError, ValueError):
                    continue
                candidate_trace = execute(task, candidate)
                if not candidate_trace["valid"] or not candidate_trace["completed"]:
                    continue
                if not set(check(task, candidate, constraints)["violations"]).issubset(original_violations):
                    continue
                reductions.append(max(0.0, base - _excess(task, candidate, constraint)))
            if reductions:
                score = sum(reductions) / len(reductions)
                if score > 1e-12:
                    stage_scores.append(dict(stage=stage_index, position=position,
                                             role=role, marginal=score))

        total = sum(item["marginal"] for item in stage_scores)
        if total > 0:
            for item in stage_scores:
                item["weight"] = item["marginal"] / total
            result[constraint_index] = dict(type=norm["type"], excess=base,
                                            stages=stage_scores)
    return result


def role_token_spans(tokenizer, completion, plan):
    """Map exact JSON action strings to completion token offsets; fail closed."""
    if not plan:
        return {}
    raw = tokenizer.decode(completion, skip_special_tokens=True,
                           clean_up_tokenization_spaces=False)
    encoded = tokenizer(raw, add_special_tokens=False, return_offsets_mapping=True)
    special = set(tokenizer.all_special_ids)
    retained_positions = [index for index, token in enumerate(completion) if token not in special]
    replay_ids = [completion[index] for index in retained_positions]
    if list(encoded["input_ids"]) != replay_ids:
        return {}
    matches = list(re.finditer(r'"(?:[^"\\]|\\.)*"', raw))
    try:
        values = [json.loads(match.group()) for match in matches]
    except json.JSONDecodeError:
        return {}
    if values != plan:
        return {}
    spans = {}
    offsets = encoded["offset_mapping"]
    for position, match in enumerate(matches):
        indices = [retained_positions[index] for index, (left, right) in enumerate(offsets)
                   if left < match.end() - 1 and right > match.start() + 1]
        if indices:
            spans[position] = indices
    return spans


def token_advantages(sequence_advantage, token_length, action_spans,
                     responsibilities, pass_rates, n_constraints, reward_scale,
                     mode="counterfactual"):
    """Redistribute, but do not increase, the failed global-constraint credit."""
    if token_length <= 0 or mode not in ("counterfactual", "shifted"):
        raise ValueError("Invalid token-credit request")
    values = [float(sequence_advantage)] * token_length
    applied = []
    if n_constraints <= 0 or reward_scale <= 0 or not math.isfinite(reward_scale):
        return values, applied

    for constraint_index, responsibility in responsibilities.items():
        pass_rate = float(pass_rates.get(constraint_index, 0.0))
        if not 0.0 < pass_rate < 1.0:
            continue
        targets = {}
        for stage in responsibility["stages"]:
            span = action_spans.get(stage["position"], [])
            if not span:
                continue
            token_weight = float(stage["weight"]) / len(span)
            for token_index in span:
                target = token_index
                if mode == "shifted":
                    target = (token_index + max(1, token_length // 2)) % token_length
                targets[target] = targets.get(target, 0.0) + token_weight
        total_weight = sum(targets.values())
        if total_weight <= 0:
            continue
        targets = {index: weight / total_weight for index, weight in targets.items()}
        # The reward has a 0.75 constraint-fraction term; transfer its
        # group-relative failed-vs-passed contribution to responsible tokens.
        amount = 0.75 * pass_rate / (n_constraints * reward_scale)
        if amount <= 0.0 or not math.isfinite(amount):
            continue
        for token_index in range(token_length):
            values[token_index] += amount
        for token_index, weight in targets.items():
            values[token_index] -= amount * token_length * weight
        applied.append(dict(constraint=constraint_index, amount=amount,
                            target_tokens=len(targets), mode=mode))

    if not math.isclose(sum(values) / token_length, sequence_advantage,
                        rel_tol=0.0, abs_tol=1e-7):
        raise ArithmeticError("Local credit changed the sequence mean advantage")
    return values, applied


def diagnose_rollouts(rollout_path, train_path):
    """Measure whether existing GRPO failures have identifiable joint causes."""
    rows = {row["sample_id"]: row for row in
            (json.loads(line) for line in Path(train_path).read_text(encoding="utf-8").splitlines() if line)}
    rollouts = [json.loads(line) for line in Path(rollout_path).read_text(encoding="utf-8").splitlines() if line]
    if len(rollouts) != 384:
        raise ValueError(f"Expected 384 fixed training rollouts, found {len(rollouts)}")
    counts = {kind: Counter() for kind in ("budget", "deadline")}
    unique = {kind: set() for kind in counts}
    multiple = {kind: set() for kind in counts}
    examples = []
    for item in rollouts:
        row = rows[item["sample_id"]]
        plan = item["plan"]
        if plan is None:
            continue
        constraints = row["gold"]["constraints"]
        violations = set(check(row["task"], plan, constraints)["violations"])
        attribution = counterfactual_responsibility(row["task"], plan, constraints)
        for constraint_index, constraint in enumerate(row["gold"]["constraints"]):
            kind = constraint["type"]
            if kind not in counts or constraint_index not in violations:
                continue
            support = attribution.get(constraint_index, {}).get("stages", [])
            counts[kind]["violated_rollouts"] += 1
            counts[kind]["attributable_rollouts"] += bool(support)
            counts[kind]["joint_support_ge_2"] += len(support) >= 2
            counts[kind]["responsible_stage_sum"] += len(support)
            unique[kind].add(item['sample_id'])
            if len(support) >= 2:
                multiple[kind].add(item['sample_id'])
            if support and len(examples) < 12:
                examples.append(dict(sample_id=item["sample_id"], variant=item["variant"],
                                     type=kind, support=support,
                                     normalized_excess=attribution[constraint_index]["excess"]))
    summary = {}
    for kind, counter in counts.items():
        n = counter["violated_rollouts"]
        summary[kind] = dict(violated_rollouts=n,
            attributable_rollouts=counter["attributable_rollouts"],
            joint_support_ge_2=counter["joint_support_ge_2"],
            unique_violating_samples=len(unique[kind]),
            unique_multi_responsibility_samples=len(multiple[kind]),
            mean_responsible_stages=(counter["responsible_stage_sum"] / n if n else None))
    return dict(status="complete", rollouts=len(rollouts), by_constraint=summary,
                examples=examples)
