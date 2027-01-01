from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"cmd-dpo/scripts"))
import rtmed_travel_s3 as s3


def test_budget_and_early_stop(monkeypatch):
    s1 = {"counts":{"travel":{"accepted":403,"draft_schema":4397},"retail":{"accepted":105,"draft_schema":855}}}
    s2 = {"counts":{"retail":{"accepted":124,"draft_schema":836}}}
    assert s3.need_more(s1,s2)
    assert s3.START >= s3.s2.START+s3.s2.LIMIT
    assert s3.START+s3.LIMIT < 34000000
    s1["counts"]["travel"].update(accepted=404,draft_schema=4396)
    assert not s3.need_more(s1,s2)
    s2["counts"]["retail"]["accepted"] -= 1
    with pytest.raises(ValueError, match="Incomplete S2"):
        s3.need_more(s1,s2)
    s2["counts"]["retail"]["accepted"] += 1
    monkeypatch.setattr(s3,"LIMIT",5718)
    with pytest.raises(ValueError, match="ceiling"):
        s3.need_more(s1,s2)


def test_model_only_timing_clarification():
    prompt = "A request"
    assert s3.augment(prompt,None) == s3.augment(prompt,None)
    draft = "You are a travel planning assistant. FORMAT CONTRACT:"
    assert s3.augment(prompt,draft) == (prompt,draft+s3.TIMING)
    assert s3.augment(prompt,"Edit") == (prompt,"Edit"+s3.TIMING+s3.EDIT)
    assert "db_lookup_key" not in s3.TIMING+s3.EDIT
    with pytest.raises(ValueError,match="domain"):
        s3.augment(prompt,"Retail FORMAT CONTRACT:")
