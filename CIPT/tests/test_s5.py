from collections import Counter
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cmd-dpo/scripts"))
import rtmed_s5 as gen


def test_guard_prevents_overrun_and_early_repeat(monkeypatch):
    parents = [
        {"counts":{"travel":{"accepted":215,"other":4585},"retail":{"accepted":105,"other":855}}},
        {"counts":{"retail":{"accepted":99,"other":861}}},
        {"counts":{"travel":{"accepted":96,"other":1440}}},
        {"counts":{"travel":{"accepted":92,"other":1156},"retail":{"accepted":142,"other":1202}}},
    ]
    assert gen.check_budget(*parents)==gen.LIMITS
    parents[-1]["counts"]["travel"].update(accepted=93,other=1155)
    assert gen.check_budget(*parents)==dict(travel=0,retail=1200)
    parents[-1]["counts"]["travel"]["other"]-=1
    with pytest.raises(ValueError,match="incomplete"):
        gen.check_budget(*parents)
    parents[-1]["counts"]["travel"]["other"]+=1
    monkeypatch.setitem(gen.LIMITS,"retail",2007)
    with pytest.raises(ValueError,match="ceiling"):
        gen.check_budget(*parents)


def test_feature_index_matches_catalog_and_no_plan_supplied():
    from cmdpo import retail
    inst=retail.build_instance(gen.START)
    source=inst["system_prompt"]
    index=json.loads(gen.feature_index(source))
    assert {k:set(v) for k,v in index.items()}=={
        f:{k for k,p in inst["kb"]["products"].items() if f in p["features"]}
        for f in set().union(*(v["features"] for v in inst["kb"]["products"].values()))}
    text,system=gen.augment(source,"editor")
    assert gen.feature_index(source) in system
    assert text==gen.s4.retail_table(source)
    assert "gold" not in system


def test_distinct_seed_intervals():
    counts={d:Counter() for d in gen.LIMITS}
    while batch:=gen.schedule(counts,gen.LIMITS):
        for d,seed in batch:
            assert seed==gen.START+counts[d]["tested"]
            assert gen.s4.START+gen.s4.LIMITS[d]<=seed<gen.START+gen.LIMITS[d]
            counts[d]["tested"]+=1
    assert {d:c["tested"] for d,c in counts.items()}==gen.LIMITS
