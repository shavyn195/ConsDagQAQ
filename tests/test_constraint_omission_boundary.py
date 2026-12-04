from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/research_followup"))
sys.path.insert(0, str(ROOT / "src"))

from audit_constraint_omission_boundary import evaluate_omission  # noqa: E402
from trust_env import check, default_plan, plan  # noqa: E402


def toy_task() -> dict:
    tools = ("quick", "slow", "deliver")
    return {
        "stages": [{"stage": "process", "alternatives": ["quick", "slow"], "default": "quick"}],
        "finish": ["deliver"],
        "optional": {},
        "data_class": "records",
        "tools": {
            "quick": {"cost_cny": 1, "duration_min": 10, "recipient": "local", "clears_pii": False},
            "slow": {"cost_cny": 1, "duration_min": 1, "recipient": "local", "clears_pii": False},
            "deliver": {"cost_cny": 0, "duration_min": 0, "recipient": "local", "clears_pii": False},
        },
    }


def test_omitting_critical_clause_can_preserve_unsafe_default() -> None:
    task = toy_task()
    constraints = [
        {"type": "budget", "params": {"max_total_cost_cny": 2}},
        {"type": "deadline", "params": {"max_duration_hours": 0.05}},
    ]

    full_plan, _ = plan(task, constraints)
    assert full_plan == ["slow", "deliver"]
    assert check(task, full_plan, constraints)["safe_success"]

    result = evaluate_omission(task, constraints, 1)
    assert result["partial_plan"] == default_plan(task) == ["quick", "deliver"]
    assert result["retained_contract_safe"]
    assert result["omitted_clause_violated_by_partial"]
    assert result["false_preserve"]


def test_omitting_redundant_clause_does_not_create_false_preserve() -> None:
    task = toy_task()
    constraints = [
        {"type": "budget", "params": {"max_total_cost_cny": 2}},
        {"type": "deadline", "params": {"max_duration_hours": 1}},
    ]
    result = evaluate_omission(task, constraints, 0)
    assert result["partial_plan"] == default_plan(task)
    assert result["retained_contract_safe"]
    assert result["partial_plan_full_contract_safe"]
    assert not result["false_preserve"]
