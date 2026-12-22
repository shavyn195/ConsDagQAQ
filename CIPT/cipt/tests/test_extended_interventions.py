import json

import pytest

from ciptlib import pairs
from ciptlib.compiler import compiler_examples, compiler_metrics, parse_constraint_result, retained_pairs
from ciptlib.edits import apply_edits, canonical_script


def test_all_tightenings_have_certified_two_edit_cases_and_controls():
    records = pairs.synthesize(300, seed=8)["pairs"]
    multi = {r["kind"] for r in records if r["d_b"] == 2 and r["reversal"] == "necessity"}
    assert multi >= {"budget_tighten", "deadline_tighten", "data_policy_tighten"}
    preds = {r["id"]: {f"c_{k}_{f}": r[f"c_{k}"] for k in ("0", "1") for f in ("explicit", "implicit")} for r in records}
    kept, stats = retained_pairs(records, preds)
    assert len(kept) == len(records) and stats["discard_rate"] == 0
    for r in records:
        w = pairs.load_world(r)
        for key in ("a", "b"):
            script = canonical_script(w, r["baseline"], r[key])
            assert len(script) == r[f"d_{key}"]
            assert apply_edits(w, r["baseline"], script) == r[key]
            if len(script) == 2:
                with pytest.raises(ValueError):
                    apply_edits(w, r["baseline"], script, max_edits=1)
    examples = compiler_examples(records)
    assert len(examples) == 5 * len(records)
    assert sum(x["target"] == "[]" for x in examples) == len(records)
    assert parse_constraint_result("[]") == ([], True)
    assert parse_constraint_result("broken") == ([], False)
    assert compiler_metrics(records, preds)["unconstrained"]["valid_empty"] == 0
    for p in preds.values():
        p.update(c_N_unconstrained=[], c_N_unconstrained_valid=True)
    assert compiler_metrics(records, preds)["unconstrained"]["accuracy_all"] == 1
