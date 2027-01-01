"""No network or GPU. Validate the CC stop gate, ordered generation and recovery."""
from collections import Counter
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/x) for x in (".", "scripts", "cmd-dpo", "cmd-dpo/scripts")]
import cc_closeout as close
import rtmed5090 as stream
import rtmed_link as link


def results():
    base = {k: 0.5 for k in close.SUITES}
    return {"base": base, **{arm: [dict(base) for _ in range(3)] for arm in close.ARMS}}


def test_no_release_on_missing_negative_or_single_seed_result():
    data = results()
    assert not close.decision(data)["release_gpu"]
    data["cc_opd"][0].update(ifeval=0.65, ifbench=0.61)
    assert not close.decision(data)["release_gpu"]
    data["cc_opd"][1]["ifbench"] = 0.55
    assert close.decision(data)["release_gpu"]
    data["cc_opd"][2]["muldimif"] = 0.45
    assert not close.decision(data)["release_gpu"]
    data["teacher"].pop()
    with pytest.raises(ValueError):
        close.decision(data)


def test_live_milestones_count_each_source_only_once(tmp_path, monkeypatch):
    import dual_prefix as live
    monkeypatch.setattr(live, "ROOT", tmp_path)
    state = {"local": prefix(), "remote": {
        d: dict(world_trials=n, retained=n, reasons={"accepted": n})
        for d, n in (("travel", 896), ("retail", 1))}}
    assert live.boundary(state) == 896 + 8
    assert live.paths(state, "remote")[-1] == "raw/retail/0000000.json"
    state["remote"]["retail"]["retained"] += 1
    with pytest.raises(ValueError):
        live.boundary(state)
    assert live.next_threshold() == 570
    folder = tmp_path / "prefix-0623"
    for copy in ("first", "repeat"):
        (folder/copy).mkdir(parents=True)
        (folder/copy/"report.json").write_bytes(b"{}")
    assert live.next_threshold() == 570
    digest = hashlib.sha256(b"{}").hexdigest()
    (folder/"verified.json").write_text(json.dumps(dict(report=digest, total=623)))
    assert live.next_threshold() == 823
    (folder/"first/report.json").write_bytes(b"other")
    with pytest.raises(ValueError):
        live.next_threshold()


def test_students_only_differ_in_shaping():
    cc = dict(seed=0, teacher="frozen", shaping=True, self_teacher=False,
              config={"budget": {"student_steps": 200}})
    opd = dict(cc, shaping=False)
    close.check_identity(cc, opd, 0)
    for k, val in [("teacher", "other"), ("seed", 1), ("shaping", True), ("self_teacher", True)]:
        with pytest.raises(ValueError):
            close.check_identity(cc, dict(opd, **{k: val}), 0)


@pytest.mark.parametrize("as_mapping", [True, False])
def test_audit_counts_prompt_tokens_even_when_chat_returns_mapping(as_mapping):
    import dual_audit as audit
    class Tokenizer:
        def apply_chat_template(self, *args, **kwargs):
            ids = [1]*1947
            return {"input_ids": ids, "attention_mask": ids} if as_mapping else ids

        def encode(self, text, add_special_tokens=False):
            return [2]*int(text)

    tok = Tokenizer()
    row = dict(status="accepted", pair=dict(id="x", domain="retail", seed=32022799,
               system_prompt="s", query="q", chosen={"text":"76"}, rejected={"text":"103"}),
               sft={"target_with_trace":"3079"})
    source, error = audit.classify(row, tok, "5.19.0")
    assert source == "accepted" and error["reason"] == "overlength"
    assert error["lengths"] == {"chosen":2024, "rejected":2051, "sft":5027}
    assert audit.classify(row, tok)[0] == "overlength"
    row["sft"]["target_with_trace"] = "2148"
    assert audit.classify(row, tok, "5.19.0") == ("accepted", None)
    row["sft"]["target_with_trace"] = "2149"
    assert audit.classify(row, tok, "5.19.0")[1]["lengths"]["sft"] == 4097
    assert audit.classify({"status": "draft_schema"}, tok) == ("draft_schema", None)


def prefix():
    return dict(sha256=stream.LOCAL_ID, **{d: dict(retained=7, target=t, world_trials=18,
                reasons={"accepted": 7, "other": 11}) for d, t in stream.QUOTAS.items()})


def test_separate_seeds_and_joint_budget():
    local = stream.validate_prefix(prefix())
    counts = {d: Counter(accepted=1, other=4) for d in stream.QUOTAS}
    jobs = stream.schedule(local, counts)
    assert len(jobs) == len(set(jobs)) == stream.BATCH
    for domain in stream.QUOTAS:
        seeds = [s for d, s in jobs if d == domain]
        assert seeds and min(seeds) >= 32000000+stream.CAP[domain]
        assert seeds == list(range(stream.START+5, stream.START+5+len(seeds)))
    counts["travel"] = Counter(accepted=889)
    counts["retail"] = Counter(other=stream.CAP["retail"]-19)
    assert stream.schedule(local, counts) == [("retail", stream.START+stream.CAP["retail"]-19)]
    local["travel"]["retained"] += 1
    with pytest.raises(ValueError):
        stream.validate_prefix(local)


def test_frozen_prefix_cache_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("TONGYI_JUDGE_CACHE", str(tmp_path/"cache"))
    jobs = stream.schedule(prefix(), {d: Counter() for d in stream.QUOTAS})[:8]
    calls = []
    def reply(prompts):
        calls.append(prompts)
        return ["a trip" if r[1] == 200 else "invalid" for r in prompts]
    rows = stream.batch(jobs, reply)
    assert any(r["status"] == "draft_schema" for r in rows)
    assert stream.batch(jobs, lambda _: pytest.fail("unnecessary generation")) == rows
    for (domain, seed), row in zip(jobs, rows, strict=True):
        stream.original.replay(row, domain, seed, stream.Client())
        if row.get("calls"):
            broken = deepcopy(row)
            broken["calls"][0]["prompt"] += "changed"
            with pytest.raises(ValueError):
                stream.original.replay(broken, domain, seed, stream.Client())
    assert any(len(requests) > 1 for requests in calls)


def test_dialog_retry_does_not_swap_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("TONGYI_JUDGE_CACHE", str(tmp_path/"cache"))
    jobs = [("retail", stream.START+i) for i in range(5)]
    responses = {200: "two items", 160: "some supplies", 3072: "invalid"}
    rows = stream.batch(jobs, lambda reqs: [responses[r[1]] for r in reqs])
    assert all([c["role"] for c in row["calls"]] == ["query", "retry", "draft"] for row in rows)


@pytest.mark.parametrize("name", ["../unexpected", "raw/retail/0000000.json", "raw/travel/0000000.json"])
def test_archive_needs_matching_digest_and_member_name(tmp_path, name):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for n in ("experiment.identity.json", name):
            member = tarfile.TarInfo(n)
            member.size = 2
            tar.addfile(member, io.BytesIO(b"{}"))
    buf.seek(0)
    h = hashlib.sha256(b"{}").hexdigest()
    selection = dict(identity_sha256=h, raw_sha256={name: "bad" if "retail" in name else h})
    if "travel" in name:
        link.safe_extract(buf, tmp_path, selection)
        assert json.loads((tmp_path/name).read_text()) == {}
    else:
        with pytest.raises(ValueError):
            link.safe_extract(buf, tmp_path, selection)
