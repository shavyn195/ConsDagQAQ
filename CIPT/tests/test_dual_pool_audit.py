import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import dual_pool_audit as pool


def test_cumulative_budget_counts_all_attempts():
    sources = {"s1":{"counts":{"travel":{"accepted":5,"failed":95},"retail":{"accepted":12}}}}
    result = pool.account({"travel":19900,"retail":15980},{"travel":401,"retail":300},sources)
    assert result["travel"] == dict(used=20000,left=0,kept=401,target=896,gap=495)
    assert result["retail"]["left"] == 8
    sources["s1"]["counts"]["travel"]["failed"] += 1
    with pytest.raises(ValueError,match="Ceiling"):
        pool.account({"travel":19900,"retail":15980},{},sources)


def test_prompt_mapping_and_eos_are_counted():
    class Tokenizer:
        def encode(self, text, add_special_tokens):
            assert not add_special_tokens
            return list(text)
    prefix = {"input_ids":[9,7,6,5],"attention_mask":[1]*4}
    assert pool.check_lengths(Tokenizer(),prefix,["a","bc","def"],8) == [6,7,8]
    with pytest.raises(ValueError,match="budget"):
        pool.check_lengths(Tokenizer(),prefix,["a","bc","def"],7)


def test_reject_changed_boundary_or_second_pass(tmp_path):
    def save(path, obj):
        path.write_text(json.dumps(obj),encoding="utf8")
        return pool.digest(path)
    b = save(tmp_path/"boundary.json",dict(parent=pool.PARENT))
    for trial in ("first","repeat"):
        folder = tmp_path/trial
        folder.mkdir()
        files = {name:save(folder/name,{}) for name in sorted(pool.FILES)}
        h = save(folder/"report.json",dict(review_only=True,boundary=b,sha256=files))
    save(tmp_path/"verified.json",dict(review_only=True,report=h))
    assert pool.snapshot(tmp_path)[0]["boundary"] == b
    save(tmp_path/"repeat/ledger.jsonl",dict(edited=True))
    with pytest.raises(ValueError, match="Changed ledger"):
        pool.snapshot(tmp_path)
    save(tmp_path/"boundary.json",dict(parent=pool.PARENT,extra=True))
    with pytest.raises(ValueError, match="Boundary"):
        pool.snapshot(tmp_path)


def test_overlays_do_not_silently_override_prior_edits(tmp_path):
    a,b = tmp_path/"a.tsv",tmp_path/"b.tsv"
    for file in (a,b):
        file.write_text("pair_id\tedited_query\nx\t"+file.name+"\n",encoding="utf8")
    patches, hashes = pool.load_overlays([a])
    assert patches["x"]["edited_query"] == a.name and hashes[a.name] == pool.digest(a)
    with pytest.raises(ValueError,match="Duplicate semantic"):
        pool.load_overlays([a,b])
