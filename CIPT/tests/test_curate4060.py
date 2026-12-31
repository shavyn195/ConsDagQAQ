from copy import deepcopy
import csv
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / x) for x in (".", "cmd-dpo", "cmd-dpo/scripts")]
import curate4060 as cur
from cmdpo import retail


def source():
    p = dict(id="retail_ex", query="A wireless device.", domain="retail",
             profile=dict(required_features=["wireless"]), prefs=["Birch", "StoreWest"],
             chosen={"text": "untouched"}, rejected={"text": "untouched negative"})
    t = dict(query=p["query"], target="untouched")
    patch = dict(pair_id=p["id"], candidate_sha256=cur.signature(p, t),
                 basis="profile_reconstruction",
                 edited_query="I'd like compatible wireless gear from Birch or available at StoreWest.")
    return p, t, patch


def test_request_only_edit_leaves_all_targets_and_originals_intact():
    p, t, patch = source()
    old = deepcopy([p, t])
    a, b = cur.edit(p, t, patch)
    assert a["query"] == b["query"] == patch["edited_query"]
    assert [p, t] == old
    for new, original in ((a, p), (b, t)):
        assert new["query_basis"] == "profile_reconstruction"
        assert {k:v for k,v in new.items() if k in original and k != "query"} == {
            k:v for k,v in original.items() if k != "query"}


@pytest.mark.parametrize("side", ["chosen", "rejected", "sft"])
def test_patch_cannot_transfer_to_changed_target(side):
    p, t, patch = source()
    if side == "sft":
        t["target"] = "changed"
    else:
        p[side]["text"] = "changed"
    with pytest.raises(ValueError, match="different source"):
        cur.edit(p, t, patch)


@pytest.mark.parametrize("old,new", [
    ("wireless", "portable"), ("wireless", "wireless streaming"),
    ("Birch", "Aster"), ("StoreWest", "MarketNorth"),
    ("gear", "gear for $50"), ("gear", "<plan>gear</plan>"),
])
def test_wrong_feature_role_or_literal_amount_rejected(old, new):
    p, t, patch = source()
    patch["edited_query"] = patch["edited_query"].replace(old, new)
    with pytest.raises(ValueError):
        cur.edit(p, t, patch)


def test_redundant_extras_detected_even_in_feasible_bundle():
    inst = retail.build_instance(32002640)
    plan = retail.plan_for(["P_headset_0", "P_printer_1"], inst["kb"])
    assert cur.redundant_keys(plan, inst) == ["P_printer_1"]
    assert cur.redundant_keys(retail.plan_for(["P_headset_0"], inst["kb"]), inst) == []


def test_review_sheet_matches_rebuilt_profiles_without_any_model_or_dataset():
    with (ROOT/"cmd-dpo/curation/checked-03.tsv").open(encoding="utf8") as f:
        entries = list(csv.DictReader(f, delimiter="\t"))
    assert len({e["pair_id"] for e in entries}) == len(entries) == 126
    assert len({e["edited_query"].casefold() for e in entries}) == len(entries)
    for entry in entries:
        d, _, seed, _ = entry["pair_id"].split("_")
        inst = cur.rev.world(d, int(seed))
        p = dict(id=entry["pair_id"], query="source", domain=d,
                 profile=inst["profile"], prefs=inst["prefs"])
        t = dict(query=p["query"])
        a, _ = cur.edit(p, t, dict(entry, candidate_sha256=cur.signature(p, t)))
        assert not cur.rev.query_risks(a["query"], d)
