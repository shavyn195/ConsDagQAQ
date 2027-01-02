import sys
from pathlib import Path
import pytest
from copy import deepcopy

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import s12_repair as repair
import train_s12_5090 as runner
import s12_gate as gate
import collect_rtmed_run as mirror


def test_s12_collection_isolated():
    profile = mirror.profile(s12=True)
    assert profile[0] == repair.OUT and profile[2] == runner.MANIFEST
    assert profile[4] == runner.TAG
    with pytest.raises(ValueError):
        mirror.profile(s9=True, s12=True)


def test_scope_by_domain_and_drift():
    row = dict(
        query="I want a reliable pair of headphones", seed=32023448, domain="retail"
    )
    assert repair.adjust(row) == "I want a pair of headphones"
    assert repair.adjust(dict(row, domain="travel")) == row["query"]
    with pytest.raises(ValueError):
        repair.adjust(dict(row, query="Other request"))


def test_unreviewed_model_flags_stop_release():
    with pytest.raises(ValueError, match="unreviewed"):
        gate.reviewed(dict(seed=-1, id="unknown"))
    with pytest.raises(ValueError, match="scope"):
        gate.reviewed(
            dict(
                seed=32021517,
                query="portable",
                profile=dict(required_features=["offline-play"]),
            )
        )


def test_gate_checks_each_stratum_and_no_label_changes():
    meta = dict(
        parent=runner.PARENT,
        generation=repair.GEN,
        target_pairs=1600,
        target_eval=320,
        target_reached=True,
        by_domain=dict(travel=896, retail=704),
        verifier="paper_order_v10",
        sha256=dict.fromkeys(("pairs.jsonl", "sft.jsonl", "eval.jsonl")),
    )
    good = dict(
        manifest=runner.MANIFEST,
        changed_winners=0,
        changed_hard=0,
        matched_travel=896,
        retail_supported=704,
        supervision=4800,
        held=320,
        strata={
            n: {"10": 20, "01": 20, "00": 184} for n in ("2/3", "2/4", "3/4", "3/5")
        },
        reviewed=40,
        flags=40,
        unresolved=0,
    )
    runner.validate(good, meta)
    bad = deepcopy(good)
    bad["strata"]["2/3"]["10"] += 1
    bad["strata"]["2/4"]["10"] -= 1
    for sample in (
        bad,
        dict(good, changed_hard=1),
        dict(good, changed_winners=1),
        dict(good, reviewed=39),
        dict(good, unresolved=1),
    ):
        with pytest.raises(ValueError):
            runner.validate(sample, meta)
    with pytest.raises(ValueError):
        runner.validate(good, dict(meta, parent="unverified"))
