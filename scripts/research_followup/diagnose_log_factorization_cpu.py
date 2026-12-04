"""CPU-only signal audit for a SEVerA-style log task/constraint objective.

This consumes archived rollouts only. It does not train, sample, or mutate any
existing run. The goal is to decide whether a log-factorized scalar reward has
enough additional within-group signal to justify a new GPU control.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
# The four-arm rollouts were archived under the audited factorial run.  The
# strict-control directory contains launch/interim metadata only.
RUN = ROOT / "outputs" / "compiler_reward_evidence_20261129_v1" / "factorial"
OUT = ROOT / "reports" / "compiler_log_factorization_diagnostic_20261130.json"
REPORT = ROOT / "reports" / "compiler_log_factorization_diagnostic_20261130.md"
ARMS = ("merged_plain", "separate_plain", "merged_whiten", "separate_whiten")
SMOOTHING = (1e-4, 1e-3, 1e-2, 5e-2, 1e-1, 2.5e-1)


def read_jsonl(path: Path):
    with path.open(encoding="utf8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def group_rows(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row["batch"], row["sample_id"])].append(row)
    assert all(len(items) == 4 for items in groups.values())
    return list(groups.values())


def linear(f, c):
    return 0.5 * (f + c)


def log_factorized(f, c, epsilon):
    # Additive log utility mirrors the task/constraint decomposition while
    # retaining finite values for failed rollouts.
    return 0.5 * (math.log(epsilon + f) + math.log(epsilon + c))


def stats(groups, scorer):
    variable = constant_linear_variable = 0
    pairwise_total = pairwise_agree = 0
    signal_values = []
    abs_advantage = []
    for group in groups:
        fs = [float(item["signal"]["functional"]) for item in group]
        cs = [float(item["signal"]["semantic"]) for item in group]
        old = [linear(f, c) for f, c in zip(fs, cs)]
        new = [scorer(f, c) for f, c in zip(fs, cs)]
        if len(set(new)) > 1:
            variable += 1
        if len(set(old)) == 1 and len(set(new)) > 1:
            constant_linear_variable += 1
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                old_diff = old[i] - old[j]
                new_diff = new[i] - new[j]
                if old_diff and new_diff:
                    pairwise_total += 1
                    pairwise_agree += int(old_diff * new_diff > 0)
        mean = sum(new) / len(new)
        abs_advantage.extend(abs(value - mean) for value in new)
        signal_values.extend(new)
    return {
        "groups": len(groups),
        "variable_groups": variable,
        "linear_constant_but_new_variable": constant_linear_variable,
        "pairwise_order_agreement": (pairwise_agree / pairwise_total) if pairwise_total else None,
        "mean_abs_group_advantage": sum(abs_advantage) / len(abs_advantage),
        "min_reward": min(signal_values),
        "max_reward": max(signal_values),
    }


def main():
    all_results = {}
    for arm in ARMS:
        rows = read_jsonl(RUN / "results" / arm / "rollouts.jsonl")
        groups = group_rows(rows)
        arm_result = {"rollouts": len(rows), "groups": len(groups), "settings": {}}
        arm_result["linear"] = stats(groups, linear)
        for epsilon in SMOOTHING:
            key = f"epsilon_{epsilon:g}"
            arm_result["settings"][key] = stats(
                groups, lambda f, c, e=epsilon: log_factorized(f, c, e)
            )
        all_results[arm] = arm_result

    # A prospective GPU control must have extra signal in every arm and at
    # least one smoothing setting with a material coverage gain. This is a
    # diagnostic gate, not a post-hoc claim about downstream quality.
    gate_rows = []
    for epsilon in SMOOTHING:
        key = f"epsilon_{epsilon:g}"
        deltas = [
            all_results[arm]["settings"][key]["linear_constant_but_new_variable"]
            for arm in ARMS
        ]
        gate_rows.append({
            "epsilon": epsilon,
            "coverage_deltas": deltas,
            "all_arms_positive": all(value > 0 for value in deltas),
            "max_delta": max(deltas),
        })
    eligible = [row for row in gate_rows if row["all_arms_positive"] and row["max_delta"] >= 8]
    result = {
        "status": "complete",
        "run": str(RUN.relative_to(ROOT)),
        "arms": all_results,
        "gate": {
            "criterion": "all four arms gain at least one constant-linear group and one arm gains >=8 groups",
            "settings": gate_rows,
            "gpu_control_candidate": bool(eligible),
            "eligible": eligible,
        },
    }
    OUT.write_text(json.dumps(result, indent=2), encoding="utf8")
    lines = [
        "# SEVerA 风格双目标对数奖励：CPU 信号诊断",
        "",
        "输入为完整字段四臂已归档训练 rollout；本轮不训练、不采样、不覆盖历史结果。",
        "",
        "| arm | eps | 线性恒定但对数可区分组数 | 对数可区分组数 | 组内排序一致率 | 平均绝对优势 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for arm in ARMS:
        for epsilon in SMOOTHING:
            item = all_results[arm]["settings"][f"epsilon_{epsilon:g}"]
            lines.append(
                f"| {arm} | {epsilon:g} | {item['linear_constant_but_new_variable']} | "
                f"{item['variable_groups']} | {item['pairwise_order_agreement'] or 0:.3f} | "
                f"{item['mean_abs_group_advantage']:.6f} |"
            )
    lines += [
        "",
        f"GPU 后继候选：`{result['gate']['gpu_control_candidate']}`。",
        "判据：四个臂都必须新增可区分组，且至少一个臂新增不少于 8 组；否则只保留 CPU 负/弱信号诊断，不占用服务器 GPU。",
    ]
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
