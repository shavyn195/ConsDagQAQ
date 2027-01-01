import hashlib
import json
from collections import Counter
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"cmd-dpo/scripts"))
import rtmed_s6 as gen


def test_final_budget_and_gap(monkeypatch):
    def counts(t=0,r=0):
        return {"counts":{d:{"accepted":1,"other":n-1}
                         for d,n in (("travel",t),("retail",r)) if n}}
    parents=[counts(4800,960),counts(r=960),counts(1536),counts(1248,1344),counts(1440,1200)]
    freeze=hashlib.sha256(json.dumps(parents[3],sort_keys=True).encode()).hexdigest()
    monkeypatch.setattr(gen,"S4_EVIDENCE",freeze)
    assert gen.check_budget(*parents)=={"travel":1493,"retail":806}
    for domain in gen.LIMITS:
        row=parents[-1]["counts"][domain]
        total=sum(row.values())
        threshold=gen.rt.QUOTAS[domain]-gen.S4_KEPT[domain]
        row.update(accepted=threshold,other=total-threshold)
        assert gen.check_budget(*parents)[domain]==0
    row["other"]-=1
    with pytest.raises(ValueError,match="S5 incomplete"):
        gen.check_budget(*parents)
    row["other"]+=1
    monkeypatch.setitem(gen.LIMITS,"retail",807)
    with pytest.raises(ValueError,match="ceiling"):
        gen.check_budget(*parents)


@pytest.mark.parametrize("travel,retail",[(1493,806),(0,806),(1493,0),(0,0)])
def test_tail_schedule_no_padding_or_overlap(travel,retail):
    limits=dict(travel=travel,retail=retail)
    counts={d:Counter() for d in limits}
    while batch:=gen.schedule(counts,limits):
        for d,seed in batch:
            assert seed==gen.START+counts[d]["tested"]
            assert seed>=gen.s5.START+gen.s5.LIMITS[d]
            counts[d]["tested"]+=1
    assert {d:c["tested"] for d,c in counts.items()}==limits


def test_domain_preserves_prompt_protocol():
    for p,s,module in [
        ('The user has constraints {"domain": "travel"}',None,gen.s3),
        ("travel planning assistant","editor",gen.s3),
        ("request","FORMAT CONTRACT: retail product recommendation assistant",gen.s5),
    ]:
        assert gen.augment(p,s)==module.augment(p,s)
