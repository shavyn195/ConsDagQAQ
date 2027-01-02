import sys
from pathlib import Path
import pytest

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root / "scripts"), str(root / "cmd-dpo/scripts")]
import s8_queries
import train_s8_5090 as run
import train_s7_5090 as prev
import collect_rtmed_run as mirror


def test_request_uses_duration_and_bundle_level_features():
    p = dict(days=3, start_date="2027-01-04", end_date="2027-01-06")
    for seed in range(32):
        q = s8_queries.query("travel", seed, p, ["cultural", "local"])
        assert "three-day" in q and "weekend" not in q and "cultural experiences" in q
        q = s8_queries.query(
            "retail",
            seed,
            dict(required_features=["wireless", "microphone"]),
            ["Aster", "ShopRiver"],
        )
        assert all(
            k in q
            for k in ("wireless connectivity", "a microphone", "Aster", "ShopRiver")
        )
        assert "wireless microphone" not in q
    with pytest.raises(ValueError, match="date"):
        s8_queries.query("travel", 2, dict(p, days=4), ["local"])


def test_audit_identity_and_isolated_three_seed_plan():
    cfg = prev.matrix.load_device_config(prev.matrix.CFG)
    jobs = prev.build_plan(cfg, "tok", data=run.DATA, conf=run.CONF, tag_name=run.TAG)
    assert len(jobs) == 29
    for idx, (folder, seed, stage, cmd) in enumerate(jobs):
        phase = "probe" if idx < 2 else "main"
        assert folder == f"runs/rtx5090_v1/{phase}/{run.TAG}/seed{seed}"
        assert stage.startswith("cmdpo_") and "rtmed_s7" not in str(cmd)
        assert cmd[cmd.index("--data") + 1] == str(run.DATA)
        assert cmd[cmd.index("--device-config") + 1] == run.CONF.as_posix()
    assert mirror.profile(s8=True)[2:5] == (run.MANIFEST, "s8", run.TAG)
    with pytest.raises(ValueError):
        mirror.profile("0" * 64, s8=True)


def test_tokenizer_normalization_preserves_audit_metrics():
    def report(path, n=1):
        return dict(
            tokenizer=path, pair_distribution=dict(travel=dict(tokenizer=path, n=n))
        )

    a = report(r"models\Qwen3-4B-Instruct-2507")
    b = report("/remote/models/Qwen3-4B-Instruct-2507")
    assert run.canonical(a) == run.canonical(b)
    assert run.canonical(a) != run.canonical(report(b["tokenizer"], 2))
    with pytest.raises(ValueError):
        run.canonical(report("different"))
