import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from s9_preference_audit import retail, travel


def test_retail_compatibility_cost_features_and_individual_hits():
    def product(brand, store, price, features, category="printer"):
        return dict(
            brand=brand,
            retailer=store,
            price=price,
            features=features,
            category=category,
        )

    catalog = dict(
        a=product("A", "Y", 10, ["wireless", "colour"]),
        b=product("B", "Y", 10, ["mic"], "headset"),
        c=product("A", "X", 8, ["mic"], "headset"),
        d=product("B", "X", 10, ["colour"]),
    )
    db = dict(products=catalog, compatibility_graph=dict(incompatible_pairs=["a|c"]))
    row = dict(
        id="r",
        profile=dict(budget=20, required_features=["colour", "mic"]),
        prefs=["A", "X"],
        chosen=dict(soft=0.5),
    )
    items = [dict(db_lookup_key=k) for k in ("a", "b")]
    result = retail(row, db, items)
    assert "higher" in result and "no_tradeoff" not in result
    catalog["d"]["features"].append("wireless")
    result = retail(row, db, items)
    assert "no_tradeoff" in result and "preserve_hits" not in result
    db["compatibility_graph"]["incompatible_pairs"] = []
    assert retail(row, db, items)["preserve_hits"]["keys"] == ("a", "c")
    catalog["c"]["price"] = 10.01
    assert "higher" not in retail(row, db, items)
    row["chosen"]["soft"] = 1
    with pytest.raises(ValueError):
        retail(row, db, items)


def test_same_city_and_existing_attributes_preserved():
    row = dict(id="q", prefs=["local"], chosen=dict(soft=0))
    items = [dict(type="activity", db_lookup_key="a")]
    db = dict(
        activities=dict(
            a=dict(city="A", price=10, attrs=["cheap"]),
            b=dict(city="B", price=8, attrs=["cheap", "local"]),
            c=dict(city="A", price=8, attrs=["local"]),
        )
    )
    assert not travel(row, db, items)
    db["activities"]["c"]["attrs"].append("cheap")
    assert travel(row, db, items)["swap"]["key"] == "c"
