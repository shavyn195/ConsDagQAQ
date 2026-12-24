import argparse
from contextlib import nullcontext
import copy
import json
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
from unittest.mock import patch
import pytest
import torch

from cmdpo.train import backward_sft_window
from ciptlib.paired_metrics import edit_diagnostics
from ciptlib.pairs import synthesize
from common.training import save_checkpoint, load_checkpoint

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
    from run_reproduction import build_plan
    from validate_matrix import validate_jobs
    from evaluate_benchmarks import resume_cache, read_rows, row_seed
    import run_stage
    from verify_local import commands


def test_accumulation_matches_unsplit_exact_response_gradient():
    class Toy(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.lookup = torch.nn.Embedding(12, 12)
            self.config = SimpleNamespace(use_cache=True)

        def forward(self, input_ids, attention_mask, logits_to_keep):
            return SimpleNamespace(logits=self.lookup(input_ids)[:, -logits_to_keep:])

    encoded = []
    for prefix, response in [([1,2],[3,4]), ([2],[6,7,8,9,9,7,5]), ([9,1,3,2],[1])]:
        encoded.append(dict(input_ids=prefix+response, labels=[-100]*len(prefix)+response,
                            response_mask=[0]*len(prefix)+[1]*len(response)))
    model = Toy()
    out = []
    with patch("cmdpo.train.autocast", return_value=nullcontext()):
        for per in (1,2,3):
            model.zero_grad()
            loss = backward_sft_window(None, model, "cpu", encoded, per, 0)
            out.append((loss,model.lookup.weight.grad.clone()))
    for loss, grad in out[1:]:
        assert loss == pytest.approx(out[0][0], rel=1e-6)
        torch.testing.assert_close(grad, out[0][1])


def test_lost_state_and_swapped_weights(tmp_path):
    class Fake:
        peft_config = {}
        def save_pretrained(self, path):
            path.mkdir(exist_ok=True)
            (path / "adapter_model.safetensors").write_bytes(b"first")
            (path / "adapter_config.json").write_text("{}")
    model = Fake()
    save_checkpoint(tmp_path, model, SimpleNamespace(state_dict=lambda: {}), None, 1)
    (tmp_path / "adapter/adapter_model.safetensors").write_bytes(b"other")
    with pytest.raises(RuntimeError, match="mismatch"):
        load_checkpoint(tmp_path, model)
    (tmp_path / "trainer_state.pt").unlink()
    with pytest.raises(RuntimeError, match="Orphan"):
        load_checkpoint(tmp_path, model)


def test_resume_unicode_and_incomplete_tail(tmp_path):
    p = tmp_path / "responses.jsonl"
    response = dict(id="q",sample=0,response="x\u2028y\u0085z")
    raw = json.dumps(response,ensure_ascii=False).encode()
    p.write_bytes(raw+b"\n"+b'{"id": "z')
    assert resume_cache(p,{("q",0)}) == {("q",0)}
    assert read_rows(p) == [response]
    assert p.with_suffix(".partial").read_bytes() == b'{"id": "z'
    p.write_bytes(raw)
    assert resume_cache(p,{("q",0)}) and p.read_bytes().endswith(b"\n")
    p.write_bytes(raw+b"\n"+raw)
    with pytest.raises(ValueError):
        resume_cache(p,{("q",0)})
    p.write_bytes(b"broken\n"+raw)
    with pytest.raises(ValueError):
        resume_cache(p,{("q",0)})
    assert len({row_seed(3,k,s) for k in ["a","b"] for s in range(3)}) == 6


def test_explicit_empty_vs_unnecessary_edit():
    records = synthesize(6)["pairs"]
    rows = [dict(form="unconstrained",id=r["id"],which="0",success=True,edit_cost=1,
                 generated=['[{"op":"insert"}]']) for r in records]
    result = edit_diagnostics(records,rows,"unconstrained")
    assert result["unnecessary_edits"] == 6 and result["preserved"] == 0
    assert result["constant_top1"] and not result["minimum_cost_success"]


def test_matrix_dependencies_and_failures(tmp_path):
    jobs = build_plan("a800", [0,1], ["cmdpo","ccopd","cipt"], "infer", "vllm", "train",
                      tmp_path, True, 120, True, True, True, True)
    assert validate_jobs(jobs)["jobs"] == len(jobs)
    with pytest.raises(ValueError, match="producer"):
        validate_jobs([j for j in jobs if j["name"] != "ccopd_teacher"])
    with pytest.raises(ValueError, match="Duplicate"):
        validate_jobs(jobs + [jobs[0]])
    wrong = copy.deepcopy(jobs)
    cmd = next(j["command"] for j in wrong if j["name"]=="ccopd_ifeval_cc_opd_score")
    cmd[cmd.index("--samples")+1]="2"
    with pytest.raises(ValueError, match="Mismatch"):
        validate_jobs(wrong)
    assert validate_jobs(build_plan("a800",[1],["cmdpo","ccopd","cipt"],"infer","hf"))["ok"]


def test_all_planned_cli_arguments_parse_without_starting_jobs(tmp_path):
    # Capture each script's own ArgumentParser before it can touch data, models or APIs.
    jobs = build_plan("a800", [0,1,2], ["cmdpo","ccopd","cipt"], "infer", "vllm", "train",
                      tmp_path, True, 120, True, True, True, True)
    jobs += build_plan("a800", [0], ["cmdpo","ccopd","cipt"], "infer", "hf")
    parsers = {}
    class Stop(BaseException):
        pass
    def capture(parser,*a,**kw):
        parsers[script] = parser
        raise Stop()
    for job in jobs:
        cmd = job["command"]
        script = ROOT / cmd[1]
        if script not in parsers:
            with patch.object(sys, "path", [str(script.parent), *sys.path]), patch.object(
                    argparse.ArgumentParser, "parse_args",capture), pytest.raises(Stop):
                runpy.run_path(str(script),run_name="__main__")
        parsers[script].parse_args(cmd[2:])
    assert len(parsers) >= 10


def test_skip_depends_on_data_and_expected_outputs(tmp_path):
    path = tmp_path/"data.jsonl"
    path.write_text("one")
    folder = tmp_path/"results"
    folder.mkdir()
    outfile = folder/"responses.jsonl"
    cmd = ["python","scripts/evaluate_benchmarks.py","--stage","generate","--data",str(path),"--out",str(folder)]
    def fake(*a,**kw):
        outfile.write_text("ok")
        return 0
    with patch.object(run_stage,"ROOT",tmp_path), patch.object(run_stage,"code_hash",return_value="a"), patch.object(
            run_stage.subprocess,"call",side_effect=fake) as launch:
        def run():
            assert run_stage.run("cm_generate",cmd,"test",tmp_path/"log",False,0)
        run()
        run()
        assert launch.call_count == 1
        path.write_text("two")
        run()
        outfile.write_text("no")
        run()
        assert launch.call_count == 3


def test_demo_isolation():
    jobs = dict(commands(["cmdpo","ccopd"],0))
    assert "ccopd_opd_vanilla" in jobs and "cmdpo_sft" in jobs
    assert all("/local_v11" in str(cmd) for cmd in jobs.values())


def test_baseline_reserves_one_check_and_respects_constraints():
    from ciptlib.inference import verify_with_baseline
    from ciptlib.pairs import load_world
    from ciptlib.edits import script_text
    row = next(r for r in synthesize(24)["pairs"] if r["d_a"] == 0 and r["d_b"] > 0)
    w, base = load_world(row),row["baseline"]
    fix = (script_text(row,"b"), -1.)
    assert verify_with_baseline(w,base,row["c_0"],[fix])["edit_cost"] == 0
    assert not verify_with_baseline(w,base,row["c_1"],[fix])["accepted"]
    assert not verify_with_baseline(w,base,row["c_1"],[("bad",0.),fix])["accepted"]
    assert verify_with_baseline(w,base,row["c_1"],[fix,("bad",0.)])["workflow"] == row["b"]


def test_empty_full_hir_holdout_can_be_hashed_as_input_only(tmp_path):
    holdout = tmp_path / "eval.jsonl"
    holdout.touch()
    assert run_stage.artifact_hashes([holdout],allow_empty=True)
    assert run_stage.artifact_hashes([holdout]) is None


def test_checkpoint_target_module_set_has_stable_order(tmp_path):
    from common.training import adapter_digest
    class Fake:
        peft_config = {}
        def save_pretrained(self, path):
            path.mkdir(exist_ok=True)
            (path / "adapter_model.safetensors").write_bytes(b"same")
            (path / "adapter_config.json").write_text(json.dumps({"target_modules": self.targets}))
    model = Fake()
    for name, targets in [("a", ["o","q"]), ("b", ["q","o"])]:
        model.targets = targets
        save_checkpoint(tmp_path/name, model, SimpleNamespace(state_dict=lambda: {}),None,1)
    assert adapter_digest(tmp_path/"a/adapter") == adapter_digest(tmp_path/"b/adapter")
