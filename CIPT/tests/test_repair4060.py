"""Offline unit tests for the separate, non-production repair pass."""
from copy import deepcopy
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / f) for f in (".", "cmd-dpo", "cmd-dpo/scripts")]
import repair4060 as repair
from cmdpo import retail, schema, verifier


def route():
    kb = {"home": "H", "cities": ["H", "A", "B"],
          "flights": {k: {"from": k[0], "to": k[1], "duration": 100, "price": 10}
                      for k in ("HA", "AB", "BH", "AH")},
          "hotels": {"a": {"city": "A", "price": 5}, "b": {"city": "B", "price": 6}},
          "activities": {"visit": {"city": "A", "price": 8}},
          "travel_time": {f"{x}|{y}": (0 if x == y else 70) for x in "HAB" for y in "HAB"}}
    xs = [schema.PlanItem("", "flight", 1, "HA", 99, "08:00", "19:00"),
          schema.PlanItem("", "hotel", 1, "a", 4),
          schema.PlanItem("", "activity", 2, "visit", 3, "10:00", "12:00"),
          schema.PlanItem("", "flight", 3, "AB", 11, "14:00", "16:00"),
          schema.PlanItem("", "hotel", 3, "b", 5)]
    return schema.Plan(xs, 0, []), dict(kb=kb, profile=dict(days=3, budget=60, eta=2), prefs=[])


def test_replan_unique_return_and_missing_night_without_modifying_source():
    plan, inst = route()
    frozen = deepcopy(plan)
    fixed, ops = repair.reconcile_route(plan, inst)
    assert plan == frozen
    assert [x.db_lookup_key for x in fixed.items] == ["HA", "a", "visit", "AB", "b", "BH"]
    assert fixed.items[0].end_time == "09:40"
    assert [x.day for x in fixed.items] == [1, 1, 2, 2, 2, 3]
    assert {a[0] for a in ops} >= {"complete_return", "advance_arrival_and_stay"}
    assert fixed.total_stated_cost == 49 and fixed.destinations_visited == ["A", "B"]
    assert repair.score(fixed, inst, "travel")[0]["verdict"]["feasible"]
    assert repair.reconcile_route(fixed, inst) == (fixed, [])
    inst["profile"]["budget"] = 40
    assert not repair.score(fixed, inst, "travel")[0]["verdict"]["feasible"]


def test_no_invented_visit_clock_or_ambiguous_flight():
    plan, inst = route()
    plan.items[2].start_time = None
    with pytest.raises(repair.Unresolved, match="missing_visit_time"):
        repair.reconcile_route(plan, inst)
    plan, inst = route()
    inst["kb"]["flights"]["BH2"] = inst["kb"]["flights"]["BH"]
    with pytest.raises(repair.Unresolved, match="no_unique_return"):
        repair.reconcile_route(plan, inst)


def test_no_extra_stop_from_airport_and_no_guessing_a_hotel():
    plan, inst = route()
    plan.items.pop()
    with pytest.raises(repair.Unresolved, match="airport_only_coverage"):
        repair.reconcile_route(plan, inst)
    plan.items.pop(1)
    with pytest.raises(repair.Unresolved, match="no_unique_previous_hotel"):
        repair.reconcile_route(plan, inst)


def test_only_reuse_unique_existing_hotel_on_extension():
    plan, inst = route()
    inst["profile"].update(days=4)
    fixed, ops = repair.reconcile_route(plan, inst)
    assert ["extend_hotel", 2, "a"] in ops
    assert not repair.review.itinerary(fixed, inst)
    assert verifier.verify_travel(fixed, inst["profile"], inst["kb"], validation="robustness").feasible


def test_terminal_return_is_bound_to_last_day():
    plan, inst = route()
    plan.items = plan.items[:3] + [schema.PlanItem("", "flight", 2, "AH", 10, "15:00", "16:40")]
    inst["profile"].update(eta=1)
    fixed, ops = repair.reconcile_route(plan, inst)
    assert fixed.items[-1].day == 3 and ["move_return", 2, 3, "AH"] in ops
    assert not any(op[0] == "complete_return" for op in ops)


def collection(keys):
    return retail.RetailPlan([retail.ProductItem("incorrect", k, 1) for k in keys], 0)


def test_superfluous_products_removed_and_lost_negative_is_not_relabelled():
    inst = retail.build_instance(32002640)
    src = collection(["P_headset_0", "P_printer_1", "P_printer_4", "P_cartridge_1"])
    bad = collection([x.db_lookup_key for x in src.items] + ["P_cartridge_2"])
    fixed, actions = repair.basket(src, inst, headset=True)
    assert len(src.items) == 4 and len(actions) == 3
    assert fixed.total_stated_cost == 80.8 and fixed.items[0].name == "Cobalt headset 0"
    v = retail.verify_retail(bad, inst["profile"], inst["kb"])
    assert not v.hard["compat"]
    with pytest.raises(repair.Unresolved, match="negative_no_longer_valid"):
        repair.basket(bad, inst, match=fixed, failures=v.hard, headset=True)


def test_retail_negative_must_retain_actual_failure_type():
    inst = retail.build_instance(32002640)
    products = inst["kb"]["products"]
    key = next(k for k, v in products.items() if v["category"] == "headset"
               and "noise-cancelling" not in v["features"])
    fixed, _ = repair.basket(collection(["P_headset_0"]), inst)
    failures = dict(feature=False, compat=True, cost=True)
    loser, _ = repair.basket(collection([key, "P_printer_1"]), inst, match=fixed, failures=failures)
    assert [x.db_lookup_key for x in loser.items] == [key]
    assert repair.score(loser, inst, "retail")[0]["verdict"]["hard"] == failures
    with pytest.raises(repair.Unresolved):
        repair.basket(loser, inst, match=fixed, failures=dict(feature=True, compat=True, cost=False))


def test_ambiguous_query_is_never_overwritten():
    q = dict(domain="retail", prefs=["Cobalt", "ShopRiver"],
             query="I prefer brands like Cobalt or ShopRiver.")
    original = deepcopy(q)
    assert "query.retailer_role" in repair.query_flags(q, collection(["P_headset_0"]))
    assert "retailer ShopRiver" in repair.review_request(q)["text"]
    assert q == original
