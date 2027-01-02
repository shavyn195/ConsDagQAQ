from pathlib import Path
import sys
import gzip
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE / "scripts"), str(HERE / "cmd-dpo/scripts")]
import cm_s13_fresh as fresh


def test_context_and_question_only_change(monkeypatch, tmp_path):
    from cmdpo import synthesis, retail

    batch = []
    for mod, d in [(synthesis, "travel"), (retail, "retail")]:
        inst = mod.build_instance(fresh.START[d])
        q1, q2 = fresh.make_queries(d, inst)
        assert q1 != q2
        item = {k: inst[k] for k in ("seed", "profile", "prefs", "system_prompt", "kb")}
        item.update(id=d, domain=d, query=q1, reworded=q2)
        batch.append(item)
    payload = b"".join(fresh.encode(x) + b"\n" for x in batch)
    (tmp_path / "worlds0.jsonl.gz").write_bytes(gzip.compress(payload))
    fresh.save(
        tmp_path / "manifest.json", {"sha256": {"0": fresh.sha256(payload).hexdigest()}}
    )
    monkeypatch.setattr(fresh, "SIZE", 2)
    a, b = [fresh.get_block(tmp_path, 0, k) for k in fresh.VARIANTS]
    for x, y in zip(a, b):
        assert x.pop("query") != y.pop("query") and x == y
        assert "gold" not in x and "reworded" not in x
    (tmp_path / "worlds0.jsonl.gz").write_bytes(gzip.compress(payload + b" "))
    with pytest.raises(ValueError, match="drift"):
        fresh.get_block(tmp_path, 0, "primary")


def test_pairing_by_world():
    a = [dict(id=i, feasible=(i < 70), robust_feasible=(i < 30)) for i in range(100)]
    b = [dict(id=i, feasible=(i >= 50)) for i in range(100)]
    comp = fresh.compare(a, b)
    assert comp["feasible"]["wins"] == 50 and comp["feasible"]["losses"] == 30
    assert comp["feasible"]["delta_pp"] == 20
    assert comp["robust_feasible"]["delta_pp"] == -20
    with pytest.raises(ValueError):
        fresh.compare(a, b[::-1])


def test_outputs_verified_and_not_regenerated(monkeypatch, tmp_path):
    from cmdpo import retail, evaluate

    inst = retail.build_instance(fresh.START["retail"])
    item = {k: inst[k] for k in ("seed", "profile", "prefs", "system_prompt", "kb")}
    item.update(id="retail", domain="retail", query="request")
    monkeypatch.setattr(fresh, "ROOT", tmp_path)
    monkeypatch.setattr(fresh, "CFG", Path(__file__))
    monkeypatch.setattr(fresh, "check_setup", lambda: None)
    monkeypatch.setattr(evaluate, "generate", lambda *a, **kw: [inst["gold"].render()])

    def run():
        return fresh.execute_block(None, "primary", 0, "base", [item])

    rows = run()
    assert fresh.measure(rows)["strict"] == 1
    monkeypatch.setattr(
        evaluate, "generate", lambda *a, **kw: pytest.fail("duplicate generation")
    )
    assert run() == rows
    (tmp_path / "primary/base/0.json.gz").write_bytes(b"x")
    with pytest.raises(ValueError, match="drift"):
        run()
