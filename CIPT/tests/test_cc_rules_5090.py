"""Protocol checks for the additional CC rule evaluation. Never launch a model."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import cc_rules_5090 as rules
import check_cc_parity as parity
import evaluate_benchmarks as bench
from common import official_benchmarks as scores


def test_reference_token_parity():
    assert parity.compare_reward() == 5424


def test_exact_span_and_few_shot_difference(tmp_path):
    rows = [
        dict(id="a", kind="ifeval_like", criteria=["Use bullets."],
             prompt="Write a note.\n\nConstraints:\n- Use bullets."),
        dict(id="b", kind="constraint_table", criteria=["Use bullets."],
             prompt="# Example 1:\nUse bullets.\n**Question**: Respond.\n\nConstraints:\n- Use bullets."),
    ]
    f = tmp_path / "train.jsonl"
    f.write_text("".join(json.dumps(r)+"\n" for r in rows))
    report = parity.compare_prompts(f)
    assert report["exact"] == 1 and report["total"] == 2
    assert report["affected_rows"] == 1 and not report["unexplained"]


def test_adapter_must_match_checkpoint(monkeypatch, tmp_path):
    monkeypatch.setattr(rules, "RUN", tmp_path)
    path = tmp_path / "seed2/distill_cc_opd/adapter"
    path.mkdir(parents=True)
    for name in ("adapter_config.json", "adapter_model.safetensors"):
        (path / name).write_text("frozen")
    rules.save(tmp_path / "seed2/ccopd_distill.done",
               {"outputs": {str(f.resolve()):rules.digest(f) for f in path.iterdir()}})
    assert rules.adapter("cc_opd", 2) == path
    (path / "adapter_config.json").write_text("changed")
    with pytest.raises(ValueError, match="differs"):
        rules.adapter("cc_opd", 2)
    with pytest.raises(ValueError):
        rules.adapter("base", 1)


def test_three_draws_equal_level_weight_and_cache_integrity(monkeypatch, tmp_path):
    monkeypatch.setattr(rules, "DATA", tmp_path)
    monkeypatch.setattr(rules, "OUT", tmp_path / "out")
    monkeypatch.setattr(rules, "SUITES", {"muldimif": 5})
    rows = [dict(id=str(i), prompt="q", benchmark="muldimif", source={"difficulty":k})
            for i, k in enumerate([1, 1, 2, 3, 4])]
    (tmp_path / "muldimif.jsonl").write_text("".join(json.dumps(r)+"\n" for r in rows))

    def fake(args, pending, cfg, engine):
        assert args.samples == 3 and args.temperature == 0.6 and args.top_p == 1.0
        assert args.max_tokens == 4096 and args.backend == "vllm"
        for row in pending:
            for i in range(3):
                yield dict(id=row["id"], sample=i, response="pass" if i == 0 or
                           (i == 1 and row["source"]["difficulty"] == 1) else "fail")

    monkeypatch.setattr(bench, "generate", fake)
    monkeypatch.setattr(scores, "table_score", lambda gt, text: dict(pass_all=int(text == "pass")))
    args = rules.args_for("muldimif", "base", 0, None)
    bench.main(args + ["--stage", "generate"])
    bench.main(args + ["--stage", "generate"])
    rules.score("base", 0)
    assert rules.verify("base", 0)["muldimif"] == pytest.approx(1.25/3)
    f = tmp_path / "out/seed0/base/muldimif/responses.jsonl"
    assert len(f.read_text().splitlines()) == 15
    f.write_text(f.read_text() + "\n")
    with pytest.raises(ValueError, match="Unverified"):
        rules.verify("base", 0)


def test_paired_deltas(monkeypatch, tmp_path):
    monkeypatch.setattr(rules, "OUT", tmp_path)
    monkeypatch.setattr(rules, "verify", lambda arm, seed: {name: (seed+1)/10 if arm == "cc_opd" else .2
                                                           for name in rules.SUITES})
    rules.summary()
    stats = rules.read(tmp_path / "summary.json")["cc_minus_opd"]["ifeval"]
    assert stats["seed_pp"] == pytest.approx([-10, 0, 10])
    assert stats["mean_pp"] == pytest.approx(0) and stats["sd_pp"] == pytest.approx(10)
