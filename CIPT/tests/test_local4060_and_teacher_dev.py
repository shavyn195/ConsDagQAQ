"""Offline tests for the isolated 4060 stream and teacher diagnostics."""
import json
from pathlib import Path
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part) for part in (".", "cmd-dpo", "cmd-dpo/scripts", "cc-opd", "cc-opd/scripts")]
import local4060_rtmed as stream
import teacher_dev
import teacher_signal_probe
from ccopd.grpo import group_diagnostics


def test_dev_excludes_reworded_constraints_and_repeats():
    def row(n, q):
        return dict(id=str(n), kind="ifeval_like", prompt=q + "\n\nConstraints:\n- test")
    pool = [row(1, " A "), row(2, "B"), row(3, "c"), row(4, "C"), row(5, "D")]
    blocked = [row(11, "a"), row(2, "x")]
    chosen = teacher_dev.pick(pool, blocked, 2, lambda r: True)
    assert chosen == teacher_dev.pick(pool[::-1], blocked, 2, lambda r: True)
    assert {r["prompt"][0].lower() for r in chosen} == {"c", "d"}
    with pytest.raises(ValueError):
        teacher_dev.pick(pool, blocked, 3, lambda r: True)


def test_dev_reports_paired_results():
    def outcome(idx, ok):
        return {"id": idx, "pass": dict(pass_all=ok, n_pass=int(ok), n_instr=1), "truncated": False}
    a = [outcome(1, True), outcome(2, False)]
    b = [outcome(1, False), outcome(2, True)]
    stats = teacher_dev.summarize({"base": a, "100": b})["100"]
    assert stats["wins"] == stats["losses"] == stats["strict"] == 1
    with pytest.raises(ValueError):
        teacher_dev.summarize({"base": a, "100": b[::-1]})


def test_mixed_and_no_signal_groups():
    rows = [{"row": {"kind": k}, "response_ids": [2]} for k in ("rule", "rule", "judge") for _ in range(8)]
    gids = [i // 8 for i in range(24)]
    d = group_diagnostics(rows, [0] * 8 + [1] * 12 + [0] * 4, gids, 2)
    assert d["rule"]["all_pass"] == d["rule"]["all_fail"] == 1
    assert d["rule"]["mixed"] == 0
    assert d["judge"]["mixed"] == 1 and d["judge"]["first_four_mixed"] == 0
    with pytest.raises(ValueError):
        group_diagnostics(rows, [0] * 24, [1] * 24, 2)


def test_paired_four_vs_eight_counts_all_subsets():
    group = {"kind": "rule", "rewards": [0]*7+[1], "truncated": [False]*8}
    result = teacher_signal_probe.summarize_rewards([group])["rule"]
    assert result["mixed4_fraction"] == 0.5 and result["mixed8_fraction"] == 1
    assert result["first4_mixed"] == 0
    with pytest.raises(ValueError):
        teacher_signal_probe.summarize_rewards([dict(group, rewards=[1]*7)])


def test_temperature_guard_waits_before_new_request(monkeypatch):
    temps = iter(["84", "80", "76"])
    sleeps = []
    monkeypatch.setattr(stream.subprocess, "check_output", lambda *a, **kw: next(temps))
    monkeypatch.setattr(stream.time, "sleep", sleeps.append)
    stream.wait_for_headroom()
    assert sleeps == [3, 3]


def test_local_resume_never_calls_endpoint_twice(tmp_path, monkeypatch):
    calls = []
    def propose(domain, seed, client, **kw):
        if not kw.get("offline"):
            calls.append(seed)
        return dict(domain=domain, seed=seed, status="draft_feasible", calls=[])
    monkeypatch.setattr(stream, "propose", propose)
    for n in (2, 3):
        kept, stats = stream.stream(tmp_path, "travel", 13, n, None, threading.Event())
        assert not kept and stats["world_trials"] == n
    assert calls == [13, 14, 15]
    path = tmp_path / "raw/travel/0000001.json"
    old = json.loads(path.read_text())
    path.write_text(json.dumps(dict(old, status="accepted")))
    with pytest.raises(ValueError, match="Offline mismatch"):
        stream.stream(tmp_path, "travel", 13, 3, None, threading.Event())


def test_no_partial_pairs_or_context_overrun(monkeypatch):
    class Tokenizer:
        def apply_chat_template(self, *a, **kw):
            return "x" * 5000
        def encode(self, t, **kw):
            return list(t)
    tok = Tokenizer()
    monkeypatch.setattr(stream, "rpc", lambda *args: pytest.fail("sent oversized request"))
    with pytest.raises(ValueError, match="overflow"):
        stream.Local(tok).complete("hello", max_tokens=4096)
    monkeypatch.setattr(stream.data, "prompt_ids", lambda *a: [0] * 100)
    p = dict(system_prompt="", query="q", chosen=dict(text="a"), rejected=dict(text="b"))
    r = dict(status="accepted", pair=p, sft=dict(target_with_trace="x" * 3995))
    assert stream.eligible(r, tok) == "accepted"
    r["sft"]["target_with_trace"] += "x"
    assert stream.eligible(r, tok) == "overlength"
