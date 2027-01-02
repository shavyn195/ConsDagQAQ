import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cm_dates
import cm_screen_s9 as s9
import cm_s9_gate as gate
import cm_data_review as review
import collect_rtmed_run as mirror
import train_s7_5090 as prev


def test_dates_use_profile_only_and_reject_drift():
    for seed, (before, after, days) in cm_dates.EDITS.items():
        profile = dict(days=days, start_date="2027-01-01", end_date=f"2027-01-0{days}")
        r = dict(
            domain="travel",
            seed=seed,
            query="Plan a trip " + before + ".",
            profile=profile,
            chosen={"plan": "x"},
        )
        with pytest.raises(ValueError):
            gate.validate_rows([r])
        with pytest.raises(ValueError):
            cm_dates.clarify(dict(r, profile=dict(profile, days=1)))
        cm_dates.clarify(r)
        assert r["query"] == "Plan a trip " + after + "." and r["chosen"] == {
            "plan": "x"
        }
        gate.validate_rows([r])
        with pytest.raises(ValueError):
            cm_dates.clarify(r)


def test_never_swap_a_wireless_audio_requirement(monkeypatch):
    monkeypatch.setattr(
        gate,
        "record",
        lambda r: '{"selected":[{"category":"printer","features":["wireless"]},{"category":"headset","features":["microphone"]}]}',
    )
    with pytest.raises(ValueError, match="Audio binding"):
        gate.validate_rows(
            [dict(id="x", domain="retail", query="Need a wireless microphone")]
        )


def test_diagnostics_do_not_accept_mixed_or_truncated_outputs():
    with pytest.raises(ValueError, match="Adapter"):
        review.verify_outputs({"identity": {"job": "other"}}, {"job": "base"}, {})
    for bad in (dict(finish="abort", tokens=1), dict(finish="length", tokens=2049)):
        with pytest.raises(ValueError, match="Response length"):
            review.verify_outputs(
                dict(identity={}, outputs={"original": [bad]}), {}, {}
            )


def test_s9_uses_separate_roots_and_preserves_all_controls():
    cfg = prev.matrix.load_device_config(prev.matrix.CFG)
    jobs = prev.build_plan(
        cfg, "tok", data=s9.DATA, conf=s9.LOG / "rtx5090/device.yaml", tag_name=s9.TAG
    )
    assert len(jobs) == 29
    for root, seed, stage, cmd in jobs:
        assert root.endswith(f"/{s9.TAG}/seed{seed}") and "rtmed_s8" not in str(cmd)
        assert cmd[cmd.index("--data") + 1] == str(s9.DATA)
    assert mirror.profile(s9=True)[2:5] == (s9.MANIFEST, "s9", s9.TAG)
    with pytest.raises(ValueError):
        mirror.profile(s8=True, s9=True)
    with pytest.raises(ValueError):
        mirror.profile("a" * 64, s9=True)
