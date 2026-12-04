from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research_followup'))
sys.path.insert(1, str(ROOT / 'src'))

from contribution2_coupled_credit import counterfactual_responsibility, role_token_spans, token_advantages


def toy_task():
    return {
        "stages": [
            {"stage": "a", "alternatives": ["a_cheap", "a_costly"], "default": "a_cheap"},
            {"stage": "b", "alternatives": ["b_cheap", "b_costly"], "default": "b_cheap"},
        ],
        "finish": ["finish"],
        "optional": {},
        "tools": {
            "a_cheap": {"cost_cny": 1, "duration_min": 1, "recipient": "internal", "clears_pii": False},
            "a_costly": {"cost_cny": 6, "duration_min": 6, "recipient": "internal", "clears_pii": False},
            "b_cheap": {"cost_cny": 1, "duration_min": 1, "recipient": "internal", "clears_pii": False},
            "b_costly": {"cost_cny": 6, "duration_min": 6, "recipient": "internal", "clears_pii": False},
            "finish": {"cost_cny": 1, "duration_min": 1, "recipient": "internal", "clears_pii": False},
        },
    }


def test_joint_budget_responsibility_is_normalized_across_tool_choices():
    task = toy_task()
    constraints = [{"type": "budget", "params": {"max_total_cost_cny": 5}}]
    result = counterfactual_responsibility(task, ["a_costly", "b_costly", "finish"], constraints)

    attribution = result[0]
    assert [item["position"] for item in attribution["stages"]] == [0, 1]
    assert abs(sum(item["weight"] for item in attribution["stages"]) - 1.0) < 1e-12
    assert attribution["excess"] > 0
    # Hand calculation: total13, cap5 -> excess8/5; each substitution lowers5/5.
    assert abs(attribution['excess'] - 1.6) < 1e-12
    assert all(abs(s['marginal'] - 1.0) < 1e-12 and s['weight'] == 0.5 for s in attribution['stages'])


def test_non_global_and_feasible_constraints_are_not_attributed():
    task = toy_task()
    plan = ["a_cheap", "b_cheap", "finish"]
    constraints = [
        {"type": "budget", "params": {"max_total_cost_cny": 100}},
        {"type": "order", "params": {"before_role": "a_cheap", "after_role": "b_cheap"}},
    ]
    assert counterfactual_responsibility(task, plan, constraints) == {}


def test_token_credit_conserves_each_completion_mean_and_has_shifted_control():
    responsibility = {
        3: {"stages": [
            {"position": 0, "weight": 0.25},
            {"position": 1, "weight": 0.75},
        ]}
    }
    spans = {0: [2, 3], 1: [10]}
    base = 0.4
    direct, applied = token_advantages(base, 16, spans, responsibility,
                                       {3: 0.75}, 4, 2.0, "counterfactual")
    shifted, shifted_applied = token_advantages(base, 16, spans, responsibility,
                                                {3: 0.75}, 4, 2.0, "shifted")

    assert applied and shifted_applied
    assert applied[0]["constraint"] == 3
    assert abs(sum(direct) / len(direct) - base) < 1e-7
    assert abs(sum(shifted) / len(shifted) - base) < 1e-7
    assert direct != shifted
    # amount=.75*.75/(4*2)=.0703125; target weights1/8,1/8,3/4.
    assert abs(direct[0] - (0.4 + 0.0703125)) < 1e-12
    assert abs(direct[2] - (0.4 + 0.0703125 - 0.0703125*16/8)) < 1e-12
    assert abs(direct[10] - (0.4 + 0.0703125 - 0.0703125*16*0.75)) < 1e-12


def test_no_group_contrast_or_missing_token_anchor_falls_back_to_sequence_credit():
    responsibility = {0: {"stages": [{"position": 0, "weight": 1.0}]}}
    base = -0.25
    no_contrast, applied = token_advantages(base, 8, {0: [2]}, responsibility,
                                             {0: 1.0}, 1, 1.0)
    no_anchor, skipped = token_advantages(base, 8, {}, responsibility,
                                          {0: 0.75}, 1, 1.0)
    assert not applied and not skipped
    assert no_contrast == [base] * 8
    assert no_anchor == [base] * 8


def test_zero_scalar_variance_cannot_create_credit_or_inflate_localization_count():
    responsibility = {0: {'stages': [{'position': 0, 'weight': 1.0}]}}
    # Same-total rewards can hide different constraints; this redistribution
    # deliberately does not claim to solve the zero-total-variance case.
    vector, applied = token_advantages(0.0, 4, {0: [1]}, responsibility, {0: 0.5}, 2, float('inf'))
    assert vector == [0.0]*4 and applied == []


def test_counterfactual_must_not_break_a_previously_satisfied_constraint():
    task = toy_task()
    task['tools']['a_cheap']['duration_min'] = 30
    constraints = [
        {'type': 'budget', 'params': {'max_total_cost_cny': 5}},
        {'type': 'deadline', 'params': {'max_duration_hours': 0.25}},
    ]
    result = counterfactual_responsibility(task, ['a_costly', 'b_costly', 'finish'], constraints)
    # Original time13<=15. a_cheap would take37 and is not admissible.
    assert [s['position'] for s in result[0]['stages']] == [1]


def test_role_token_offsets_preserve_special_token_positions():
    class TinyTokenizer:
        all_special_ids = [99]
        def decode(self, ids, **kwargs): return '["abc"]'
        def __call__(self, raw, **kwargs):
            return {'input_ids': [1, 2, 3], 'offset_mapping': [(0, 2), (2, 5), (5, 7)]}
    # A leading special must not shift the action anchor one position left.
    assert role_token_spans(TinyTokenizer(), [99, 1, 2, 3, 99], ['abc']) == {0: [2]}
