import copy
import random

import pytest

from cmdpo import retail
from cmdpo.evaluate import score_outputs
from cmdpo.synthesis import synthesize_mixed


def fixture():
    kb = {"products": {
        "p": {"name": "Printer", "category": "printer", "price": 100, "features": ["colour"], "brand": "A", "retailer": "R"},
        "c": {"name": "Cartridge", "category": "cartridge", "price": 40, "features": ["high-yield"], "brand": "B", "retailer": "S"},
        "x": {"name": "Other cartridge", "category": "cartridge", "price": 70, "features": [], "brand": "B", "retailer": "S"}},
        "compatibility_edges": [retail.edge("p", "c")]}
    return kb, {"budget": 150, "required_features": ["colour", "high-yield"]}


def test_retail_grounded_verifier_and_severity():
    kb, profile = fixture()
    good = retail.plan_for(["p", "c"], kb)
    assert retail.verify_retail(good, profile, kb).feasible
    assert retail.soft_score(good, ["A"], kb) == .5
    # Hallucinated stated prices do not change the grounded cost.
    good.items[0].stated_price = 0
    assert retail.verify_retail(good, profile, kb).true_cost == 140
    bad = retail.plan_for(["p", "x"], kb)
    v = retail.verify_retail(bad, profile, kb, severity_mode="normalized")
    assert v.hard == {"cost": False, "feature": False, "compat": False}
    assert v.raw_severity == {"cost": 20, "feature": 1, "compat": 1}
    assert v.delta_v == pytest.approx((20 / 138 + 1 + 1) / 3)
    ghost = copy.deepcopy(good)
    ghost.items[1].db_lookup_key = "ghost"
    assert not retail.verify_retail(ghost, profile, kb).feasible
    assert retail.parse_plan(bad.render())[0] == bad
    assert retail.parse_plan(bad.render().replace('"stated_price":100', '"stated_price":true'))[0] is None


def test_retail_minimal_pairs_and_mixed_data_isolation():
    out = synthesize_mixed(target_pairs=100, target_eval=25, seed=20)
    assert len(out["sft"]) == len(out["pairs"]) == 100
    assert len([p for p in out["pairs"] if p["domain"] == "travel"]) == 56
    assert len([p for p in out["pairs"] if p["domain"] == "retail"]) == 44
    train_keys = {(p["domain"], p["seed"]) for p in out["pairs"]}
    eval_keys = {(p["domain"], p["seed"]) for p in out["eval"]}
    assert not train_keys & eval_keys
    assert train_keys == {(r["domain"], r["seed"]) for r in out["sft"]}
    kinds = set()
    for pair in out["pairs"]:
        if pair["domain"] != "retail":
            continue
        inst = retail.build_instance(pair["seed"])
        a, _ = retail.parse_plan(pair["chosen"]["text"])
        b, _ = retail.parse_plan(pair["rejected"]["text"])
        assert retail.verify_retail(a, pair["profile"], inst["kb"]).feasible
        v = retail.verify_retail(b, pair["profile"], inst["kb"])
        assert not v.feasible and sum(not ok for ok in v.hard.values()) == 1
        assert sum(x.db_lookup_key != y.db_lookup_key for x, y in zip(a.items, b.items)) == 1
        assert len(a.items) == len(b.items)
        for plan in (a, b):
            assert plan.total_stated_cost == round(sum(it.stated_price for it in plan.items), 2)
        kinds.add(pair["edit_kind"])
    assert kinds == set(retail.EDIT_KINDS)


def test_mixed_evaluation_uses_domain_verifier_and_full_denominator():
    out = synthesize_mixed(target_pairs=8, target_eval=6)
    texts = []
    for row in out["eval"]:
        if row["domain"] == "retail":
            inst = retail.build_instance(row["seed"])
        else:
            from cmdpo.synthesis import build_instance
            inst = build_instance(row["seed"])
        texts.append(inst["gold"].render())
    metrics = score_outputs(out["eval"], texts)
    assert metrics["pr"] == metrics["dr"] == 1
    assert set(metrics["by_domain"]) == {"travel", "retail"}
    texts[0] = "invalid"
    assert score_outputs(out["eval"], texts)["pr"] == 5 / 6
    with pytest.raises(ValueError):
        score_outputs(out["eval"], texts[:-1])
