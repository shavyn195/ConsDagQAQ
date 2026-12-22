import tempfile
from pathlib import Path

from common.provenance import bind_run, fingerprint_files


def test_identity_rejects_changed_data_and_unidentified_checkpoints():
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        data = root / "pairs.jsonl"
        data.write_text("old data")
        ident = {"data": fingerprint_files([data]), "mode": "predicted"}
        run = root / "run"
        bind_run(run, ident)
        bind_run(run, ident)
        data.write_text("new data")
        try:
            bind_run(run, {**ident, "data": fingerprint_files([data])})
        except ValueError:
            pass
        else:
            raise AssertionError("Changed training data accepted for resume")
        legacy = root / "legacy"
        legacy.mkdir()
        (legacy / "trainer_state.pt").touch()
        try:
            bind_run(legacy, ident)
        except ValueError:
            pass
        else:
            raise AssertionError("Legacy checkpoint silently adopted")


def test_stage_protocol_separates_smoke_and_formal_and_evaluates_baselines():
    import importlib.util
    spec = importlib.util.spec_from_file_location("audit_run_stage", Path(__file__).resolve().parents[1] / "scripts" / "run_stage.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    formal = dict(mod.steps_for("all", "a800", True, 2))
    smoke = dict(mod.steps_for("smoke", "a800", True, 2))
    for name in ("cmdpo_sft", "ccopd_distill", "cipt_train"):
        f, s = formal[name], smoke[name]
        assert f[f.index("--run-root") + 1] != s[s.index("--run-root") + 1]
        assert f[f.index("--data") + 1] != s[s.index("--data") + 1]
    assert {"cmdpo_eval_plain", "ccopd_eval_opd", "ccopd_eval_teacher"} <= set(formal)
    for name in ("cipt_train", "cipt_eval", "cipt_noflip", "cipt_nopair"):
        cmd = formal[name]
        assert cmd[cmd.index("--constraints") + 1] == "predicted"
        assert cmd[cmd.index("--seed") + 1] == "2"
    assert "cipt_noinv" not in formal
