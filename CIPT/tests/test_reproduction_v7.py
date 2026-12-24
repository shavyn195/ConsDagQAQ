import copy
import json
from pathlib import Path
from unittest.mock import patch

import pytest
import torch

from cmdpo import synthesis, retail
from cmdpo.rtmed import propose
from cmdpo.objective import sequence_logps
from ciptlib.compiler import compiler_examples, decode_annotation
from ciptlib.controls import margin_loss, random_negatives, rollout_context
from ciptlib.edits import apply_edits
from ciptlib.objective import cipt_loss
from ciptlib.pairs import synthesize, load_world
from ciptlib.train import pair_specs
from ciptlib.world import feasible
from common.training import finish_step
from common.official_benchmarks import score_samples
from common.planning_benchmarks import block_score
from common.released_judges import follow_metrics
from common.tongyi_judge import JudgeParseError
from ccopd.verifier import check_response

ROOT = Path(__file__).resolve().parents[1]


def test_workflow_evidence_and_scope_are_checked_without_gold():
    for r in synthesize(6)["pairs"]:
        annotations = compiler_examples([r])
        for e, k in zip(annotations, ("0_explicit", "1_explicit", "0_implicit", "1_implicit", "N")):
            request = r["request_" + k]
            cs, valid, spans = decode_annotation(e["target"], request, load_world(r))
            assert valid and cs == r.get("c_" + k[0], [])
            assert all(request[s["span"][0]:s["span"][1]].strip() for s in spans)
            if cs:
                data = json.loads(e["target"])
                data[0]["evidence"] = -1
                assert not decode_annotation(json.dumps(data), request, load_world(r))[1]
                assert not decode_annotation("[]", request, load_world(r))[1]


def test_controls_and_retention_gradient():
    for r in synthesize(12)["pairs"]:
        ctx = [r["c_0"], r["c_1"]]
        specs = pair_specs(r, "gold")[:4]
        assert len(rollout_context(r, ctx[0])["cf_prompts"]) == len(ctx[0])
        sampled = random_negatives(r, ctx, specs, 42)
        assert sampled == random_negatives(r, ctx, specs, 42)
        for i, j in ((1, 0), (2, 1)):
            candidate = json.loads(sampled[i][1])
            w = load_world(r)
            g = apply_edits(w, r["baseline"], candidate)
            assert not feasible(w, g, ctx[j]) or len(candidate) > r["d_a" if j == 0 else "d_b"]
        policy = torch.full((4,), -2.0, requires_grad=True)
        reference = policy.detach()
        m = margin_loss(r, ctx, policy, reference)
        assert m > 2 * torch.log(torch.tensor(2.0))
        m.backward()
        assert policy.grad.sign().tolist() == [-1, 1, 1, -1]
        policy.grad = None
        o = cipt_loss(*policy, *reference, use_pair=False, use_flip=False, lam_sft=.1)
        o["loss"].backward()
        assert torch.allclose(policy.grad, torch.tensor([-.05, 0., 0., -.05]))


def test_rtmed_verifies_model_outputs_and_rejects_schema_failures():
    import random
    class Client:
        model = "mock"
    for domain, module in (("travel", synthesis), ("retail", retail)):
        for seed in range(100):
            world = module.build_instance(seed)
            pair = world and module.make_pair(world, random.Random(seed))
            if pair:
                break
        assert pair
        draft = pair["rejected"]["text"]
        edited = "<rationale>Correct the violation</rationale>" + pair["chosen"]["text"]
        with patch("common.tongyi_judge.cached_complete", side_effect=["Plan this.", draft, edited]):
            out = propose(domain, seed, Client())
        assert out["status"] == "accepted"
        assert out["pair"]["chosen"]["text"] == out["sft"]["target"]
        assert "<think>" not in out["sft"]["target"] and "<think>" in out["sft"]["target_with_trace"]
        assert out["pair"]["delta_v_norm"] == pair["delta_v_norm"]
        with patch("common.tongyi_judge.cached_complete", side_effect=["Plan this.", "bad"]):
            assert propose(domain, seed, Client())["status"] == "draft_schema"


def test_lang_zh_and_heldout_support():
    gt = {"instruction_id_list": ["language:response_language"], "kwargs": [{"language": "zh"}]}
    assert check_response("这是一段使用中文写成的句子。今天天气很好，我们一起去公园散步。", gt, "ifeval_like")["pass_all"]
    assert not check_response("A paragraph written in English.", gt, "ifeval_like")["pass_all"]


def test_masked_logp_matches_dense_gradient():
    logits = torch.randn(2, 7, 32, requires_grad=True)
    y = torch.randint(0, 32, (2, 7))
    y[0, :3], y[1, :5] = -100, -100
    mask = y.ne(-100)
    wanted = torch.nn.functional.cross_entropy(logits[:, :-1].transpose(1, 2), y[:, 1:], reduction="none")
    dense = -wanted.sum(-1)
    actual = sequence_logps(logits, y, mask)
    assert torch.allclose(actual, dense)
    assert torch.allclose(torch.autograd.grad(actual.sum(), logits)[0], torch.autograd.grad(dense.sum(), logits)[0])
    param = torch.nn.Parameter(torch.tensor(2.0))
    opt = torch.optim.AdamW([param])
    param.grad = torch.tensor(float("inf"))
    with pytest.raises(FloatingPointError):
        finish_step(opt, None)
    assert param.item() == 2.0


def test_instruction_metric_does_not_switch_to_criterion_rate():
    rows = [{"id": str(i), "benchmark": "infobench", "source": {"decomposed_questions": ["A", "B"]}}
            for i in range(3)]
    scores = [{"id": r["id"], "sample": 0, "response": "a"} for r in rows]
    with patch("common.released_judges.info_score", side_effect=[
        {"pass_all": 0, "n_pass": 1}, {"pass_all": 1, "n_pass": 2}, JudgeParseError()]):
        report = score_samples(rows, scores, 1)
    assert report["accuracy"] == .5 and report["full_denominator_accuracy"] == 1 / 3
    assert report["DRFR"] == .75 and report["full_denominator_DRFR"] == .5
    assert report["sample_criteria_n"] == [4] and report["judge_parse_failures"] == 1
    h = follow_metrics([{"id": f"cat:1:{i}", "pass_all": int(i != 3), "soft": .8} for i in range(1, 6)])
    assert h["CSL"] == 2 and h["HSR"] == .8 and h["SSR"] == .8


def test_strips_validator_rejects_invalid_moves():
    source = {"problem": "(:objects a b)(:init (ontable a)(ontable b)(clear a)(clear b)(handempty))(:goal (and (on a b)))"}
    assert block_score(source, "<plan>(pick-up a)\n(stack a b)</plan>")["pass_all"]
    for bad in ("(stack a b)", "(pick-up z)", "(pick-up a)(put-down a)", "(unknown b)"):
        assert not block_score(source, f"<plan>{bad}</plan>")["pass_all"]


def test_matrix_adapters_and_protocols():
    import sys
    with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
        from run_reproduction import build_plan
        from run_stage import expected_outputs
        jobs = build_plan("a800", [0, 1], ["cmdpo", "ccopd", "cipt"], "vllm-python", "vllm")
        one = {j["name"]: j["command"] for j in jobs if j["seed"] == 0}
        assert all(expected_outputs(k, cmd) for k, cmd in one.items())
        assert {"cipt_self_cc_opd", "cipt_cm_dpo", "cipt_random_dpo", "cipt_nosft", "cipt_dpo"} <= one.keys()
        assert len([k for k in one if k.startswith("ccopd") and k.endswith("_score")]) == 35
        assert len([k for k in one if k.startswith("cmdpo") and k.endswith("_score")]) == 18
        assert not any(j["name"].endswith("_prepare") for j in jobs if j["seed"])
        assert "cc_opd.teacher" in one["ccopd_cfbench_teacher_generate"]
        assert "official_eval_v6" in " ".join(one["cmdpo_travelplanner_base_generate"])
        assert "--skip-teacher" not in one["ccopd_distill"]


def test_terminal_newlines_and_multiline_judges():
    from ccopd.hir import build_cf_instruction, render_instruction
    from common.official_benchmarks import cfbench_score
    c = ["Include details.", "End in a question.\n"]
    prompt = render_instruction("Write an email.", c)
    assert "End in a question." not in build_cf_instruction(prompt, c, 1)
    example = dict(prompt="test", criteria=[["line one\nline two\n", "主需"], ["three", "次需"]])
    class Judge:
        model = "mock"
        def complete(self, *args, **kw):
            return "line one\nline two\n\t1\n\nthree\t0"
    assert cfbench_score(example, "test", Judge())["CSR"] == .5
    class Extra(Judge):
        def complete(self, *args, **kw):
            return super().complete() + "\nignored\t1"
    with pytest.raises(JudgeParseError):
        cfbench_score(example, "test", Extra())


def test_demo_commands_are_distinct_and_do_not_shorten_full_runs():
    import sys
    with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
        from demo_controls import commands
        from run_stage import expected_outputs, steps_for
        controls = dict(commands())
        assert len(controls) == len({expected_outputs(k, c)[0] for k, c in controls.items()}) == 10
        assert "--no-pair" in controls["cipt_nopair"] and "--no-flip" in controls["cipt_noflip"]
        smoke = dict(steps_for("smoke", "a800", True, 0))
        for name in ("ccopd_distill", "ccopd_teacher", "ccopd_opd_vanilla"):
            assert "--short-probe" in smoke[name]
        assert all("--short-probe" not in cmd and "--sft-lr" not in cmd for _,cmd in steps_for("all", "a800", True, 0))


def test_symbolic_control_has_no_access_to_pair_labels():
    from ciptlib.inference import evaluate_symbolic
    records = synthesize(12)["pairs"]
    for r in records:
        for key in ("a", "b", "d_a", "d_b"):
            r.pop(key)
    upper = evaluate_symbolic(records, "gold")["forms"]["explicit"]
    assert upper["search"] == 24 and upper["noop"] == 10
    failed = evaluate_symbolic(records, "predicted")["forms"]["explicit"]
    assert failed["search"] == failed["noop"] == failed["checks"] == 0
