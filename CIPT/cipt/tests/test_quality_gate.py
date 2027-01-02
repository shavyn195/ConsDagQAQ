"""All checks are CPU-only. Never run a training job from this test."""

import json
from pathlib import Path
import sys
import pytest

from ciptlib import pairs, quality
from ciptlib.compiler import compiler_examples, decode_annotation
from ciptlib.paired_metrics import paired_decisions
from ciptlib.edits import canonical_script
from common.device_config import DeviceConfig


class Tokenizer:
    eos_token_id = 0

    def apply_chat_template(self, messages, **kwargs):
        return [1, 2]

    def __call__(self, text, **kwargs):
        return {"input_ids": [3, 4]}


def test_source_replay_and_equivalent_repairs():
    rows = pairs.synthesize(30, seed=12000000)["pairs"]
    result = quality.check_source(rows, 12000000, 30)
    assert result["distinct_catalogues"] == 30
    assert result["compiler_targets"] == 150
    r = next(x for x in rows if x["optimal_counts"][1] > 1)
    w = pairs.load_world(r)
    pool, _ = pairs._candidate_pool(
        w, dict(tool.rsplit("_", 1) for tool in r["baseline"])
    )
    alt = next(g for g, d in pairs.optimal_workflows(pool, w, r["c_1"]) if g != r["b"])
    observed = [
        dict(
            id=r["id"],
            form="implicit",
            which=str(i),
            accepted=True,
            success=True,
            workflow=g,
            edit_cost=len(canonical_script(w, r["baseline"], g)),
        )
        for i, g in enumerate([r["a"], alt])
    ]
    assert paired_decisions([r], observed, "implicit")[r["id"]]["minimum"]
    rows[0]["request_0_implicit"] = rows[0]["request_1_implicit"]
    with pytest.raises(ValueError, match="Source replay"):
        quality.check_source(rows, 12000000, 30)


def test_annotation_replay_rejects_invalid_evidence_and_partial_caches():
    r = pairs.synthesize(1)["pairs"][0]
    p = {}
    for v, x in zip(quality.VIEWS, compiler_examples([r]), strict=True):
        key = "c_" + ("N_unconstrained" if v == "N" else v)
        p[key + "_raw"] = x["target"]
        p[key], p[key + "_valid"], p[key + "_evidence"] = decode_annotation(
            x["target"], r["request_" + v], pairs.load_world(r)
        )
    preds = {r["id"]: p}
    assert quality.verify_annotations([r], preds)["outputs"] == 5
    with pytest.raises(ValueError, match="IDs"):
        quality.verify_annotations([r], {})
    p["c_0_explicit_evidence"][0]["span"][0] += 1
    with pytest.raises(ValueError, match="Raw prediction"):
        quality.verify_annotations([r], preds)


def test_enforce_actual_sequence_and_generation_limits():
    tok = Tokenizer()
    assert quality.sequence(tok, "s", "p", "t", 5, 3) == (5, 3)
    with pytest.raises(ValueError, match="max_len"):
        quality.sequence(tok, "s", "p", "t", 4, 3)
    with pytest.raises(ValueError, match="generation budget"):
        quality.sequence(tok, "s", "p", "t", 5, 2)


def test_source_gate_and_cache_reuse(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    from cmdpo import data

    monkeypatch.setattr(data, "CHAT_KWARGS", {})
    from cipt.scripts import run_cipt
    import common.modeling

    monkeypatch.setattr(common.modeling, "load_tokenizer", lambda name: Tokenizer())
    cfg = DeviceConfig(
        "test",
        dict(
            budget=dict(cipt_seed=5, cipt_worlds=30),
            train=dict(cipt=dict(max_len=128)),
            inference=dict(compiler_max_new_tokens=32, edit_max_new_tokens=32),
            models=dict(cipt=dict(compiler="same", planner="same")),
        ),
        Path("test"),
    )
    rows = pairs.synthesize(30, seed=5)["pairs"]
    path = tmp_path / "pairs.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    run_cipt.source_gate(cfg, tmp_path, path, rows)
    run_cipt.source_gate(cfg, tmp_path, path, rows)
    report = tmp_path / "quality/source/report.json"
    report.write_text("{}")
    with pytest.raises(ValueError, match="identity changed"):
        run_cipt.source_gate(cfg, tmp_path, path, rows)
