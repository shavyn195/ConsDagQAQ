"""Checks on isolated planning proposals and retail review candidates."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / path) for path in (".", "cmd-dpo", "cmd-dpo/scripts")]
import rules4060 as rules
from cmdpo import retail, schema


def visit(kind, start=None, end=None):
    return schema.PlanItem("", kind, 1, kind, 10, start, end)


def test_slots_preserve_days_order_prices_and_explicit_boundaries():
    plan = schema.Plan([visit("restaurant"), visit("activity", end="12:00"),
                        visit("restaurant", "14:00"), visit("hotel")], 40, ["A"])
    original = deepcopy(plan)
    fixed, actions = rules.complete_visits(plan, True, {})
    assert plan == original
    assert len(actions) == 3
    assert [(x.start_time, x.end_time) for x in fixed.items] == [
        ("08:00", "09:00"), ("10:00", "12:00"), ("14:00", "15:00"), (None, None)]
    rules.check_visits(plan, fixed)
    assert rules.complete_visits(fixed, True, {}) == (fixed, [])
    fixed.items[1].start_time, fixed.items[1].end_time = "11:00", "13:00"
    with pytest.raises(rules.base.Unresolved, match="anchor"):
        rules.check_visits(plan, fixed)
    fixed.items[1].day = 2
    with pytest.raises(rules.base.Unresolved, match="visit_changed"):
        rules.check_visits(plan, fixed)


def test_no_missing_time_for_time_negative_or_late_visit():
    plan = schema.Plan([visit("activity", "21:00")], 10, ["A"])
    with pytest.raises(rules.base.Unresolved, match="ambiguous_time_negative"):
        rules.complete_visits(plan, False, {})
    with pytest.raises(rules.base.Unresolved, match="outside_visit_window"):
        rules.complete_visits(plan, True, {})
    plan.items[0].start_time = None
    with pytest.raises(rules.base.Unresolved, match="outside_visit_window"):
        rules.check_visits(plan, schema.Plan([visit("activity", "21:00", "23:00")], 10, ["A"]))


def test_only_unique_terminal_return_can_get_a_proposed_departure():
    kb = {"home": "H", "flights": {"flight": {"from": "A", "to": "H", "duration": 105}}}
    plan = schema.Plan([visit("activity", "08:00", "10:00"), visit("flight")], 20, ["A"])
    fixed, ops = rules.complete_visits(plan, True, kb)
    assert ops == [[1, 1, "flight", None, None, "07:00", "08:45"]]
    assert plan.items[-1].start_time is None and fixed.items[-1].end_time == "08:45"
    with pytest.raises(rules.base.Unresolved):
        rules.complete_visits(plan, False, kb)
    kb["flights"]["other"] = kb["flights"]["flight"]
    with pytest.raises(rules.base.Unresolved):
        rules.complete_visits(plan, True, kb)
    del kb["flights"]["other"]
    kb["flights"]["flight"]["to"] = "B"
    with pytest.raises(rules.base.Unresolved):
        rules.complete_visits(plan, True, kb)


def test_only_real_one_item_same_category_swap():
    kb = retail.build_instance(32002640)["kb"]
    def plan(*keys):
        return retail.plan_for(["P_" + k for k in keys], kb)
    a = plan("headset_0", "printer_1")
    rules.check_bundle(a, plan("headset_1", "printer_1"), kb)
    for b in (a, plan("headset_1", "printer_2"), plan("console_0", "printer_1"),
              plan("headset_1"), plan("printer_1", "headset_0")):
        with pytest.raises(rules.base.Unresolved):
            rules.check_bundle(a, b, kb)
    with pytest.raises(rules.base.Unresolved):
        rules.check_bundle(plan("printer_1", "printer_3"), plan("printer_2", "printer_3"), kb)


def test_missing_or_mutated_base_fails_closed(tmp_path):
    folder = tmp_path/"checked"
    result = folder/"result"
    result.mkdir(parents=True)
    (result/"report.json").write_text("{}")
    previous = tmp_path/"base"
    previous.mkdir()
    report = dict(source=folder.as_posix(), protocol=rules.base.PROTOCOL, production=False,
                  evidence=rules.fingerprint_files([Path(rules.base.__file__), result/"report.json"]),
                  sha256={})
    rules.rev.save(previous/"report.json", report)
    with pytest.raises(ValueError, match="Changed repair files"):
        rules.verified_base(folder, previous)
    (result/"report.json").write_text('{"other":true}')
    with pytest.raises(ValueError, match="Wrong repair"):
        rules.verified_base(folder, previous)
