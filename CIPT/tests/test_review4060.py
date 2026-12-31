"""Offline tests for derived-only 4060 review."""
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in (".", "cmd-dpo", "cmd-dpo/scripts")]
import review4060 as review
from cmdpo import retail, synthesis, verifier


def test_snapshot_committed_prefix_only(tmp_path):
    src = tmp_path/"live"
    for d in ("travel", "retail"):
        folder = src/"raw"/d
        folder.mkdir(parents=True)
        (folder/"0000000.json").write_text("{}")
        (folder/"0000001.json").write_text("extra")
        (folder/"0000002.part").write_text("partial")
        (src/f"{d}.progress.json").write_text('{"world_trials":1}')
    (src/"experiment.identity.json").write_text("{}")
    dest = tmp_path/"frozen"
    review.freeze(src, dest)
    assert len(list((dest/"raw").rglob("*.*"))) == 2
    with pytest.raises(FileExistsError):
        review.freeze(src, dest)
    assert (src/"raw/travel/0000001.json").read_text() == "extra"


def test_retail_accounting_does_not_change_items_or_preferences():
    inst = retail.build_instance(32000004)
    gold = inst["gold"]
    plan = deepcopy(gold)
    plan.items[0].name = "invented brand"
    plan.items[0].stated_price = plan.total_stated_cost = 99999
    fixed = review.fixed_fields(plan, inst["kb"], False)
    assert fixed == gold
    assert plan.items[0].name == "invented brand"
    assert review.fixed_fields(fixed, inst["kb"], False) == fixed
    assert review.summary_trace(fixed, inst).endswith(gold.render())


def test_flight_repair_never_invents_return_day_or_departure():
    inst = synthesis.build_instance(32000006)
    plan = deepcopy(inst["gold"])
    flight = plan.items[0]
    flight.end_time = "12:34"
    flight.stated_price = 1
    plan.destinations_visited = [inst["kb"]["home"]]
    plan.items.pop()
    fixed = review.fixed_fields(plan, inst["kb"], True, flight_times=True)
    assert fixed.items[0].end_time == inst["gold"].items[0].end_time
    assert fixed.items[0].stated_price == inst["gold"].items[0].stated_price
    assert fixed.items[0].db_lookup_key == flight.db_lookup_key
    assert "missing_final_return" in review.itinerary(fixed, inst)
    assert inst["kb"]["home"] not in fixed.destinations_visited
    flight.start_time = None
    assert "missing_time" in review.itinerary(review.fixed_fields(plan, inst["kb"], True,
                                                                  flight_times=True), inst)
    flight.start_time = "23:58"
    assert "flight_duration" in review.itinerary(review.fixed_fields(plan, inst["kb"], True,
                                                                     flight_times=True), inst)


def test_clamped_prices_round_trip():
    inst = synthesis.build_instance(32000006)
    x = inst["gold"].items[0]
    inst["kb"]["flights"][x.db_lookup_key]["price"] = 600
    z = review.fixed_fields(inst["gold"], inst["kb"], True)
    assert review.parse(z.render(), "travel") == z


def test_changed_negative_severity_rejected_even_if_still_infeasible():
    inst = synthesis.build_instance(32000006)
    kb, profile = inst["kb"], inst["profile"]
    win, lose = inst["gold"], deepcopy(inst["gold"])
    # The paper verifier considers adjacent timed entries only.
    lose.items[1].start_time = "09:00"
    lose.items[1].end_time = "09:30"
    assert not verifier.verify_travel(lose, profile, kb).feasible

    def side(z):
        return dict(verdict=verifier.verify_travel(z, profile, kb).to_json(),
                    soft=verifier.soft_score(z, inst["prefs"], kb))

    pair = dict(domain="travel", chosen=side(win), rejected=side(lose),
                delta_v=verifier.verify_travel(lose, profile, kb).delta_v,
                delta_v_norm=verifier.verify_travel(lose, profile, kb, severity_mode="normalized").delta_v)
    lose.items[1].start_time = "09:01"
    assert not verifier.verify_travel(lose, profile, kb).feasible
    assert "rejected.severity_changed" in review.verify_pair(pair, inst, [win, lose])


def test_query_review_is_separate_from_feature_verification():
    assert review.query_risks("A place with a duplex layout", "retail")
    assert not review.query_risks("A printer with duplex printing", "retail")
    assert review.query_risks("A trip in late September", "travel")
    assert not review.query_risks("A relaxing outdoor trip", "travel")


def test_kb_overlap_despite_changed_prompt():
    kb = {"products": {"example": {"price": 12}}}
    a = dict(seed=1, domain="retail", system_prompt="A", query="Q", kb=kb)
    b = dict(a, seed=2, system_prompt="B", query="X", kb=json.loads(json.dumps(kb)))
    assert {k for k, *_ in review.signatures(a) & review.signatures(b)} == {"kb"}
