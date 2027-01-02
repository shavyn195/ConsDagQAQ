import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import s7_dataset_report as audit
import s7_dataset_screen as screen


def test_unsubstantiated_or_truncated_outputs_do_not_pass():
    r = dict(
        query="Plan a long weekend",
        domain="travel",
        id="q",
        profile=dict(days=3, start_date="2027-09-08", end_date="2027-09-10"),
        prefs=[],
    )
    assert screen.parse(r, "DATE|long weekend") == "DATE"
    assert screen.parse(r, "DATE|Sunday") == "INVALID"
    assert screen.parse(r, "OK") == "INVALID"
    assert "selected" not in json.loads(screen.record(r))
    y = dict(id="q", raw="OK|-", finish="length", code="INVALID")
    out = audit.report(dict(results=[y]), [r])
    assert out["review"][0]["flags"] == ["weekday_only_weekend"]
    assert out["counts"]["eval/travel"]["screen_INVALID"] == 1
    with pytest.raises(ValueError):
        audit.report(dict(results=[]), [r])
    with pytest.raises(ValueError, match="wrong screening"):
        audit.report(dict(results=[dict(y, id="x")]), [r])


def test_prompt_prices_and_budget_both_sides():
    db = {
        "products": {
            "a": {"price": 0.1, "name": "A", "category": "printer"},
            "b": {"price": 0.2, "name": "B", "category": "console"},
        }
    }

    def plan(total):
        return dict(
            text="<plan>"
            + json.dumps(
                dict(
                    items=[
                        dict(db_lookup_key=k, stated_price=v["price"], name=v["name"])
                        for k, v in db["products"].items()
                    ],
                    total_stated_cost=total,
                )
            )
            + "</plan>",
            verdict={"hard": {"cost": True}},
        )

    p = dict(
        query="A printer and cartridges",
        domain="retail",
        prefs=[],
        profile=dict(budget=0.3),
        chosen=plan(0.3),
        rejected=plan(0.31),
        system_prompt="=== GROUND TRUTH DATABASE ===\n"
        + json.dumps(db)
        + "\nInstructions",
    )
    assert audit.amounts(p)[0] == ["rejected_total"]
    assert audit.omitted_categories(p) == ["cartridge"]
    p["profile"]["budget"] = 0.29
    assert audit.amounts(p)[0] == ["chosen_budget", "rejected_budget", "rejected_total"]
    assert "rejected" not in json.loads(screen.record(p))


def test_bundle_coverage_does_not_imply_device_coverage():
    db = {
        "products": {
            "a": {"category": "headset", "features": ["microphone"]},
            "b": {"category": "printer", "features": ["wireless"]},
        }
    }
    p = dict(
        query="I need a microphone with wireless connectivity. I prefer X from Y.",
        domain="retail",
        prefs=["X", "Y"],
        profile=dict(required_features=["microphone", "wireless"]),
        chosen=dict(
            text='<plan>{"items":[{"db_lookup_key":"a"},{"db_lookup_key":"b"}]}</plan>'
        ),
        system_prompt="=== GROUND TRUTH DATABASE ===\n" + json.dumps(db),
    )
    flags, proposal = audit.retail_review(p)
    assert flags == ["wireless_explicit"]
    assert audit.retail_review(dict(p, query=proposal)) == ([], None)
    db["products"]["a"]["features"].append("wireless")
    p["system_prompt"] = "=== GROUND TRUTH DATABASE ===\n" + json.dumps(db)
    assert audit.retail_review(p) == ([], None)
