import json
from collections import Counter
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"cmd-dpo/scripts"))
import rtmed_supplement as first
import rtmed_retail_s2 as second


def test_schedule_is_disjoint_and_within_combined_ceiling():
    counts = {d: Counter() for d in first.LIMITS}
    seen = set()
    while jobs := first.schedule(counts):
        assert len(jobs) <= first.rt.BATCH
        for d, seed in jobs:
            assert first.START <= seed < second.START
            assert (d, seed) not in seen
            seen.add((d, seed))
            counts[d]["accepted"] += 1
    assert len(seen) == sum(first.LIMITS.values())
    assert not second.decide({"counts": counts})
    counts["retail"] = Counter(accepted=420, draft_feasible=540)
    assert second.decide({"counts": counts})
    counts["retail"] = Counter(accepted=421, draft_feasible=539)
    assert not second.decide({"counts": counts})
    counts["retail"]["accepted"] -= 1
    with pytest.raises(ValueError, match="Incomplete"):
        second.decide({"counts": counts})


def test_retail_prompt_has_no_travel_example_or_answer():
    spec = {"domain":"retail","constraints":{"required_features":["colour","portable"]}}
    prompt = "The user has constraints "+json.dumps(spec)+", such as a brief getaway."
    q, system = second.augment(prompt, None)
    assert system is None and "getaway" not in q and json.dumps(spec) in q
    assert "db_lookup_key" not in q
    draft = "You are a retail product recommendation assistant. FORMAT CONTRACT:"
    assert second.augment("x", draft)[0] == "x"
    assert second.augment("editor input", "editor instructions")[0] == "editor input"
    assert "one key" in second.augment("x", "editor instructions")[1]


def test_length_uses_full_prompt():
    class Tokenizer:
        def apply_chat_template(self, *args, **kwargs):
            return {"input_ids":[1]*2048, "attention_mask":[1]*2048}

        def encode(self, text, **kwargs):
            return [1]*int(text)
    row = dict(status="accepted", pair=dict(system_prompt="", query="", chosen={"text": "3"},
               rejected={"text":"2047"}), sft={"target_with_trace":"2047"})
    assert first.status(row, Tokenizer()) == "accepted"
    row["sft"]["target_with_trace"] = "2048"
    assert first.status(row, Tokenizer()) == "overlength"
