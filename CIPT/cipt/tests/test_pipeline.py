"""Regression cases for compiler isolation and the executable editing protocol."""
import copy
import json
from unittest.mock import patch

import torch

from ciptlib import pairs
from ciptlib.pairs import compiler_context, planner_context
from ciptlib.compiler import parse_constraints, retained_pairs
from ciptlib.edits import apply_edits, canonical_script, script_text
from ciptlib.inference import select_verified, evaluate_generated
from ciptlib.train import evaluate_planner, pair_specs, planner_examples, intervention_window
from ciptlib.world import feasible
from common.training import epoch_window


def _pred(r):
    return {f"c_{k}_{f}": r[f"c_{k}"] for k in ("0", "1") for f in ("explicit", "implicit")}


def test_necessity_is_present_and_certified_in_both_forms():
    rs = pairs.synthesize(100)["pairs"]
    ns = [r for r in rs if r["reversal"] == "necessity"]
    assert len(ns) >= 10  # old savings formula silently discarded the entire pool
    kept, stats = retained_pairs(rs, {r["id"]: _pred(r) for r in rs})
    assert len(kept) == len(rs) and stats["discard_rate"] == 0
    for r in ns:
        assert r["d_a"] == 0 and r["d_b"] in (1, 2)
        after = r["intervention"]["after"]
        assert "restricted" in r["request_1_implicit"]
        assert r["world"]["policy_options"]["restricted_" + after["type"]] == after.get("value", after.get("level"))


def test_compiler_malformed_items_fail_the_whole_prediction():
    for bad in ({"type": "budget"}, {"type": "budget", "value": float("inf")},
                {"type": "data_policy", "level": []}, {"type": []}):
        assert parse_constraints(json.dumps([{"type": "budget", "value": 100}, bad])) == []
    r = pairs.synthesize(1)["pairs"][0]
    w = pairs.load_world(r)
    assert parse_constraints('[{"type":"must_use","tool":"ghost"}]', w) == []
    assert not feasible(w, r["a"], [{"type": "budget"}])


def test_predicted_context_has_no_request_or_gold_fallback():
    r = pairs.synthesize(1)["pairs"][0]
    r["pred"] = _pred(r)
    r["request_0_explicit"] = "ORACLE_SECRET_DO_NOT_FORWARD"
    specs = pair_specs(r, "predicted")
    assert all("ORACLE_SECRET" not in prompt for prompt, _ in specs)
    assert all("BASELINE G0" in prompt for prompt, _ in specs)
    assert specs[0][0] == specs[4][0]  # same canonical predicates => automatic invariance
    r["pred"]["c_0_implicit"] = []
    try:
        pair_specs(r, "predicted")
    except ValueError:
        pass
    else:
        raise AssertionError("Missing implicit prediction silently recovered")


def test_planner_sft_uses_compiled_views_and_fails_before_loading_on_missing_predictions():
    from ciptlib.train import run_planner_sft
    r = pairs.synthesize(1)["pairs"][0]
    r["pred"] = {f"c_{k}_{form}": copy.deepcopy(r[f"c_{k}"])
                  for k in ("0", "1") for form in ("explicit", "implicit")}
    # Valid non-intervention predicate differs from gold: exact gold cloning would miss this bug.
    for k in ("0", "1"):
        r["pred"][f"c_{k}_implicit"].append({"type": "budget", "value": 9876})
    exs = planner_examples([r], "predicted")
    assert len(exs) == 4
    assert "budget <= 9876" in exs[2][0] and "9876" not in exs[0][0]
    assert exs[0][1] == exs[2][1] == script_text(r, "a")
    assert exs[1][1] == exs[3][1] == script_text(r, "b")
    assert "9876" not in planner_examples([r], "gold")[2][0]
    r["pred"]["c_0_implicit"] = []
    with patch("ciptlib.train.load_causal_lm", side_effect=AssertionError("Loaded model before validation")):
        for records in ([r], []):
            try:
                run_planner_sft(None, records=records, run_dir="unused")
            except ValueError:
                pass
            else:
                raise AssertionError("Unusable predicted SFT silently accepted")


def test_implicit_ordering_names_the_analyze_variant():
    # In this generated world, variant a is defined as cheaper/slower and b as pricier/faster.
    rows = [r for r in pairs.synthesize(400, seed=0)["pairs"] if r["kind"] == "ordering_swap"]
    assert rows
    for r in rows:
        tool0 = r["c_0"][-1]["first"]
        tool1 = r["c_1"][-1]["second"]
        prop0 = "cheaper, slower" if tool0.endswith("_a") else "pricier, faster"
        prop1 = "cheaper, slower" if tool1.endswith("_a") else "pricier, faster"
        assert prop0 in r["request_0_implicit"]
        assert prop1 in r["request_1_implicit"]
        for k, form, tool in (("0", "implicit", tool0), ("1", "implicit", tool1)):
            ctx = compiler_context(r, r[f"request_{k}_{form}"])
            assert tool in ctx and "optional extra verification" in ctx


def test_planner_context_hides_intervention_only_policy_options():
    r = next(r for r in pairs.synthesize(40, seed=3)["pairs"] if r["kind"] == "budget_tighten")
    option = str(r["world"]["policy_options"]["restricted_budget"])
    assert "Workspace policy options" in compiler_context(r, r["request_1_implicit"])
    for constraints in (r["c_0"], r["c_1"], []):
        prompt = planner_context(r, "0", "ignored raw request", constraints)
        assert "Workspace policy options" not in prompt
        if constraints == r["c_1"]:
            assert f"budget <= {float(option):g}" in prompt
        else:
            assert option not in prompt


def test_preference_primary_denominator_counts_compilation_failures():
    good, bad = pairs.synthesize(2)["pairs"]
    good["pred"] = _pred(good)
    bad["pred"] = {}

    class Config:
        def resolve_device(self): return "cpu"
        def get(self, key): return 2048

    class Model:
        def eval(self): return self

    with patch("ciptlib.train._logps", return_value=[torch.tensor(v) for v in (2., 1., 1., 2.)]):
        for strict in (False, True):
            m = evaluate_planner(Config(), Model(), None, [good, bad], "predicted", strict)
            for form in m["forms"].values():
                assert form["both"] == form["both_all"] == 0.5
                assert form["conditional_both"] == 1.0 and form["compile_coverage"] == 0.5
                assert form["n_compile_failure"] == 1


def test_generated_scripts_roundtrip_and_reject_invalid_plans():
    for r in pairs.synthesize(40)["pairs"]:
        w = pairs.load_world(r)
        for label, k in (("a", "0"), ("b", "1")):
            script = canonical_script(w, r["baseline"], r[label])
            assert len(script) == r[f"d_{label}"]
            assert apply_edits(w, r["baseline"], script) == r[label]
            result = select_verified(w, r["baseline"], r[f"c_{k}"], [(script_text(r, label), -10)])
            assert result["accepted"] and result["workflow"] == r[label]
        # Full workflow lists, hallucinated tools, cyclic/ill-typed/over-budget edits fail closed.
        invalid = [json.dumps(r["a"]), 'not json',
                   '[{"op":"replace","node":"n0","tool":"ghost"}]',
                   '[{"op":"replace","node":"n0","tool":"deliver_a"}]',
                   '[{"op":"insert","node":"audit","tool":"audit","before":"n0"}]',
                   '[{}, {}]']
        assert not select_verified(w, r["baseline"], r["c_0"], [(s, 100) for s in invalid])["accepted"]
    r = next(r for r in pairs.synthesize(30)["pairs"] if r["reversal"] == "necessity")
    w = pairs.load_world(r)
    # A feasible unnecessary repair with higher likelihood must lose to no-op under C0.
    result = select_verified(w, r["baseline"], r["c_0"], [(script_text(r, "b"), 100), ("[]", -100)])
    assert result["accepted"] and result["edit_cost"] == 0
    assert not select_verified(w, r["baseline"], [{"type": "budget", "value": 0}], [("[]", 0)])["accepted"]


def test_epoch_stream_covers_tiny_and_large_datasets():
    for n, span in ((3, 20), (11903, 32)):
        stream = sum([epoch_window(n, step, span, seed=3) for step in range((2 * n + span - 1) // span)], [])
        assert sorted(stream[:n]) == sorted(stream[n:2*n]) == list(range(n))
    for args in ((0, 0, 2), (2, -1, 2), (2, 0, 0)):
        try:
            epoch_window(*args)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid epoch parameters accepted")


def test_generation_reports_gold_failures_without_using_gold_for_selection():
    r = next(r for r in pairs.synthesize(30)["pairs"] if r["reversal"] == "necessity")
    r["pred"] = _pred(r)
    # Compiler misses the tight budget. Selection may accept no-op, but gold evaluation must fail C1.
    for k in ("0", "1"):
        for f in ("explicit", "implicit"):
            r["pred"][f"c_{k}_{f}"] = [dict(c, value=999) if c["type"] == "budget" else dict(c)
                                          for c in r[f"c_{k}"]]
    r["pred"].update(c_N_unconstrained_valid=True, c_N_unconstrained=[])
    bad = copy.deepcopy(r)
    bad["id"], bad["pred"] = "compile_failure", {}

    class Config:
        def resolve_device(self): return "cpu"
        def get(self, key, default=None): return 2048 if key == "train.cipt.max_len" else default

    class Model:
        def eval(self): return self
        def generate(self, **kwargs): return torch.tensor([[5, 6]] * len(kwargs["input_ids"]))

    class Tokenizer:
        pad_token_id, eos_token_id = 0, 1
        def batch_decode(self, ids, **kwargs): return ["[]"] * len(ids)

    with patch("ciptlib.inference.prompt_ids", return_value=[5]), patch("ciptlib.inference._logps", return_value=[torch.tensor(0.)]):
        m = evaluate_generated(Config(), Model(), Tokenizer(), [r, bad], "predicted")
    for form in ("explicit", "implicit"):
        assert m["forms"][form]["n_total"] == 4
        assert m["forms"][form]["acceptance_all"] == 0.5
        assert m["forms"][form]["success_all"] == 0.25
    assert m["forms"]["unconstrained"]["success_all"] == 0.5
    assert m["forms"]["unconstrained"]["n_compiled"] == 1


def test_reversal_pools_have_equal_weights_and_resume_without_losing_coverage():
    records = [{"reversal": "strict_feasibility"}] * 7 + [{"reversal": "necessity"}] * 3
    stream = sum([intervention_window(records, step, 3, seed=7) for step in range(6)], [])
    assert sum(i >= 7 for i in stream) == len(stream) // 2
    assert sorted(stream[::2][:7]) == list(range(7))
    assert sorted(stream[1::2][:3]) == list(range(7, 10))
    assert intervention_window(records, 4, 3, seed=7) == stream[12:15]
    assert intervention_window(records[:7], 0, 3, seed=7) == epoch_window(7, 0, 3, seed=7)
