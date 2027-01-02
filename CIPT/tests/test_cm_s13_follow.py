"""Guard against test-dependent seeding and accidental selection of ablations."""

from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cm_s13_follow as f
from cm_s13 import schedule, DIRECT
from common.training import epoch_slice


def scores():
    return {
        k: dict(
            n=320,
            direct=304,
            tool=0,
            pr=(151 if k == "cm_dpo" else 150) / 320,
            strict=(121 if k == "cm_dpo" else 120) / 320,
        )
        for k in f.ARMS
    }


@pytest.mark.parametrize("arm", f.ARMS)
@pytest.mark.parametrize("key,bad", [("n", 319), ("direct", 303), ("tool", 1)])
def test_require_every_arm_clean(arm, key, bad):
    s = scores()
    assert f.allow_expand(s)
    s[arm][key] = bad
    assert not f.allow_expand(s)


@pytest.mark.parametrize("key", ["pr", "strict"])
@pytest.mark.parametrize("arm", ["sft", "dpo_plain"])
def test_no_expansion_on_tie_or_loss_even_with_raw_win(key, arm):
    s = scores()
    s["cm_dpo_raw"] = dict(s["cm_dpo"], pr=1, strict=1)
    s[arm][key] = s["cm_dpo"][key]
    assert not f.allow_expand(s)
    s[arm][key] += 1 / 320
    assert not f.allow_expand(s)


@pytest.mark.parametrize("seed", [1, 2])
def test_preserve_world_epoch_and_supervision(seed):
    n = 1600
    data = schedule(
        [
            dict(
                id=i,
                system_prompt=DIRECT,
                target="<plan>{}</plan>",
                target_with_trace="<think>ok</think>\n<plan>{}</plan>",
            )
            for i in range(n)
        ]
    )

    def stream(rows, k):
        return [rows[j] for j in epoch_slice(3 * n, 0, 3 * n, k)]

    s0 = stream(data, 0)
    si = stream(f.reordered(data, seed), seed)
    assert [r["id"] for r in si] == epoch_slice(n, 0, 3 * n, seed)
    assert [r["id"] for r in si] != [r["id"] for r in s0]
    for i in range(0, 3 * n, n):
        assert {r["id"]: r for r in si[i : i + n]} == {
            r["id"]: r for r in s0[i : i + n]
        }


def test_strict_pairing_includes_retail_fallback():
    a = [dict(id=1, feasible=True, robust_feasible=False), dict(id=2, feasible=False)]
    b = [dict(id=1, feasible=False), dict(id=2, feasible=True)]
    assert f.compare(a, b) == dict(
        feasible=dict(wins=1, losses=1), robust_feasible=dict(wins=0, losses=1)
    )
    with pytest.raises(ValueError):
        f.compare(a, b[::-1])


def test_identity_bound_to_method_and_parent(tmp_path):
    from cm_s13 import save, digest

    (tmp_path / "sft/adapter").mkdir(parents=True)
    model = tmp_path / "sft/adapter/adapter_model.safetensors"
    model.write_bytes(b"x")
    pairs = tmp_path / "pairs.jsonl"
    pairs.write_bytes(b"pair")
    path = tmp_path / "cm_dpo"
    path.mkdir()
    save(
        path / "experiment.identity.json",
        dict(
            seed=1,
            data=[dict(sha256=digest(pairs))],
            margin=True,
            soft=True,
            severity="normalized",
            sft=[dict(name=model.name, sha256=digest(model))],
        ),
    )
    f.verify_identity(tmp_path, "cm_dpo", 1, tmp_path)
    model.write_bytes(b"y")
    with pytest.raises(ValueError):
        f.verify_identity(tmp_path, "cm_dpo", 1, tmp_path)


def test_teacher_forced_signals():
    import cm_s13_signals as diag

    p = dict(
        chosen={"soft": 0.2},
        rejected={"soft": 0.2},
        hard_ok=True,
        domain="travel",
        edit_kind="time",
    )
    rows = [p, dict(p, chosen={"soft": 0.4})]
    scores = {"sft": [0, 1], "cm_dpo": [1, -1], "dpo_plain": [0, 2]}
    x = diag.group_report(rows, scores)
    assert x["all"]["cm_dpo"]["mean_delta"] == pytest.approx(-0.05)
    assert x["all"]["cm_dpo"]["mean_over_plain"] == pytest.approx(-0.1)
    assert (
        x["positive_soft"]["n"] == 1
        and x["inactive_soft"]["cm_dpo"]["above_plain"] == 1
    )
    assert x["positive_soft"]["cm_dpo"]["below_plain"] == 1
    with pytest.raises(ValueError):
        diag.group_report(rows[:1], scores)
