from collections import Counter
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cmd-dpo/scripts"))
import rtmed_s4 as gen


def test_table_keeps_all_catalog_facts():
    from cmdpo import retail
    inst=retail.build_instance(32500000)
    prompt=inst["system_prompt"]
    table,sys=gen.augment(prompt,"edit")
    header,tail=table.split(gen.DB)
    assert header==prompt.split(gen.DB)[0]
    original=json.loads(prompt.split(gen.DB)[1].splitlines()[0])
    fields,*rows=tail.splitlines()
    names=fields.split(" | ")[1:]
    result={}
    for line in rows:
        if line.startswith("compatibility_graph="):
            graph=json.loads(line.split("=",1)[1])
            break
        key,*cells=line.split(" | ")
        result[key]=dict(zip(names,map(json.loads,cells),strict=True))
    assert result==original["products"]
    assert graph==original["compatibility_graph"]
    assert "gold" not in sys
    assert all(f in gen.CAPTIONS for features in retail.FEATURES.values() for f in features)


def test_query_includes_only_requested_features():
    raw=dict(domain="retail",constraints={"required_features":["colour","microphone"]},preferences=["Dune","ShopRiver"])
    text=json.dumps(raw)
    q,_=gen.augment("The user has constraints "+text+", no numbers.",None)
    assert "colour printing" in q and "microphone" in q
    assert "duplex" not in q and "wireless" not in q and "ShopRiver" in q
    assert gen.augment("retry","Original request: previous\nWorld constraints: "+text)[0]==q


def test_both_limits_and_partial_recovery(monkeypatch):
    a={"counts":{"retail":{"accepted":105,"other":855},"travel":{"accepted":215,"other":4585}}}
    b={"counts":{"retail":{"accepted":99,"other":861}}}
    c={"counts":{"travel":{"accepted":85,"other":1451}}}
    assert gen.check_budget(a,b,c)==gen.LIMITS
    c["counts"]["travel"].update(accepted=189,other=1347)
    assert gen.check_budget(a,b,c)==dict(travel=0, retail=1344)
    counts=dict(travel=Counter(other=11),retail=Counter(other=70))
    while jobs:=gen.schedule(counts,gen.LIMITS):
        assert len(jobs)<=gen.rt.BATCH
        for d,seed in jobs:
            assert seed==gen.START+sum(counts[d].values())
            counts[d]["other"]+=1
    assert {d:sum(ct.values()) for d,ct in counts.items()}==gen.LIMITS
    monkeypatch.setitem(gen.LIMITS,"retail",3351)
    with pytest.raises(ValueError,match="ceiling"):
        gen.check_budget(a,b,c)
