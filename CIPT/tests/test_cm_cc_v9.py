import json
import random
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import torch

from ccopd.grpo import aggregate_reward
from ccopd.hir import eval_rows, train_rows, write_split
from ccopd.ppo import _token_logps
from ccopd.reward import topk_reverse_kl
from cmdpo import synthesis
from cmdpo.rtmed import propose_paired
from cmdpo.train import supervised_window, _supervised_head
from cmdpo.objective import sequence_logps
from common.tongyi_judge import cached_complete

ROOT = Path(__file__).resolve().parents[1]


def test_paired_context_and_editor_cost():
    client, editor = SimpleNamespace(model="q"), SimpleNamespace(model="d")
    for seed in range(50):
        world = synthesis.build_instance(seed)
        pair = world and synthesis.make_pair(world, random.Random(seed))
        if pair:
            break
    bad = pair["rejected"]["text"]
    good = pair["chosen"]["text"]
    fix = "<rationale>Item correction</rationale>" + good
    with patch("common.tongyi_judge.cached_complete", side_effect=["Plan a trip.", bad, fix, fix]) as ask:
        out = propose_paired("travel", seed, client, editor)
        assert out["status"] == "accepted"
        assert out["pair"]["rejected"] == out["rewrite_pair"]["rejected"]
        assert out["calls"][1]["system"].startswith(world["system_prompt"])
        assert out["calls"][2]["prompt"] == out["calls"][3]["prompt"]
        assert out["calls"][2]["system"] != out["calls"][3]["system"]
        assert [call.args[0] for call in ask.call_args_list] == [client, client, editor, editor]
    with patch("common.tongyi_judge.cached_complete", side_effect=["Plan.", good]) as ask:
        assert propose_paired("travel", seed, client)["status"] == "draft_feasible"
        assert ask.call_count == 2


def test_chat_cache_scopes_system_instructions(tmp_path):
    calls = []
    def complete(prompt, max_tokens, system=None):
        calls.append(system)
        return str(system)
    client = SimpleNamespace(model="mock", base_url="url", complete=complete)
    for text in [None, "one", "two", "one", None]:
        assert cached_complete(client, "same", system=text, cache_path=tmp_path/"calls.db") == str(text)
    assert calls == [None, "one", "two"]


def test_tail_is_not_padded_with_next_epoch():
    for epoch in range(3):
        groups = [supervised_window(15, step, 4, 7) for step in range(epoch * 4, epoch * 4 + 4)]
        assert list(map(len, groups)) == [4, 4, 4, 3]
        assert sorted(sum(groups, [])) == list(range(15))


def test_exact_token_distance_against_dp():
    with patch.object(sys, "path", [str(ROOT / "cmd-dpo/scripts"), *sys.path]):
        from audit_data import token_distance
    rng = random.Random(3)
    for _ in range(70):
        a, b = [[rng.randrange(4) for _ in range(rng.randint(0, 100))] for _ in range(2)]
        prev = list(range(len(b)+1))
        for i, x in enumerate(a):
            cur = [i+1]
            for j, y in enumerate(b):
                cur.append(min(prev[j+1]+1, cur[-1]+1, prev[j]+int(x != y)))
            prev = cur
        assert token_distance(a, b) == prev[-1]


def test_full_hir_excludes_internal_eval(tmp_path):
    rows = [{"id":str(i), "kind":"ifeval_like"} for i in range(40)]
    assert write_split(rows, tmp_path, full_hir=True) == {"train":40, "eval":0}
    assert train_rows(tmp_path/"hir.jsonl") == rows
    assert not eval_rows(tmp_path/"hir.jsonl")


def test_cc_grpo_aggregation():
    result = {"pass_all":0, "n_pass":2, "n_instr":3}
    assert aggregate_reward(result, "ir") == 0
    assert aggregate_reward(result, "cr") == pytest.approx(2/3)
    assert aggregate_reward(None, "cr") is None


@pytest.mark.parametrize("alpha", [0.0, 0.1])
def test_topk_direct_gradient(alpha):
    q = torch.randn(3, 32, requires_grad=True)
    p = torch.randn(3, 32, requires_grad=True)
    actual = topk_reverse_kl(q, p, alpha).sum()
    mix = (1-alpha)*p.detach().softmax(-1) + alpha*q.softmax(-1)
    expected = (q.softmax(-1)*(q.log_softmax(-1)-mix.log())).sum()
    assert torch.allclose(actual, expected, atol=1e-6)
    actual.backward()
    assert p.grad is None
    assert torch.allclose(q.grad, torch.autograd.grad(expected, q)[0], atol=1e-6)


def test_response_suffix_losses_and_gradients():
    class Toy(torch.nn.Module):
        def forward(self, input_ids, attention_mask=None, logits_to_keep=0):
            return SimpleNamespace(logits=param[:, -logits_to_keep:])
    param = torch.randn(2, 8, 12, requires_grad=True)
    model = Toy()
    ids = torch.randint(0, 12, (2, 8))
    mask = torch.tensor([[0,0,0,0,0,1,1,1],[0,0,1,1,1,1,0,0]])
    batch = dict(input_ids=ids, labels=ids.masked_fill(mask == 0, -100),
                 response_mask=mask, attention_mask=torch.ones_like(mask))
    expected = sequence_logps(param, batch["labels"], mask)
    cm = sequence_logps(*_supervised_head(model, batch))
    cc = torch.stack([x.sum() for x in _token_logps(model, ids, [8,6], [3,4], chunk=2)])
    gold = torch.autograd.grad(expected.sum(), param)[0]
    for actual in [cm, cc]:
        assert torch.allclose(actual, expected)
        assert torch.allclose(torch.autograd.grad(actual.sum(), param)[0], gold)


def test_extended_matrix_paths_and_full_hir(tmp_path):
    with patch.object(sys, "path", [str(ROOT / "scripts"), *sys.path]):
        from run_reproduction import build_plan
        from run_stage import expected_outputs
        from audit_hir import normalized
    assert normalized("Ａ  B") == "a b"
    jobs = build_plan("a800", [1], ["ccopd", "cmdpo"], "infer", "hf", "train",
                      tmp_path, paired_editors=True, cc_controls=True, full_hir=True)
    cmds = {j["name"]:j["command"] for j in jobs}
    assert len(jobs) == len(cmds)
    assert "--full-hir" in cmds["ccopd_prepare"]
    assert not any(k.startswith("ccopd_eval") for k in cmds)
    for arm in ("self_cc_opd", "topk_rkl", "topk_srkl", "grpo_cr"):
        cmd = cmds["ccopd_"+arm]
        path = expected_outputs("ccopd_"+arm, cmd)[0].parent
        generate = cmds["ccopd_ifeval_"+arm+"_generate"]
        assert path == ROOT / generate[generate.index("--adapter")+1]
        assert "full_hir_v9" in path.parts
    for arm in ("rewrite_cm_dpo", "rewrite_dpo_plain"):
        cmd = cmds["cmdpo_"+arm]
        assert cmd[cmd.index("--data")+1] == (tmp_path/"rewrite").as_posix()
        assert ("--no-margin" in cmd) == arm.endswith("plain")
        assert cmd[cmd.index("--run-root")+1] == cmds["cmdpo_sft"][cmds["cmdpo_sft"].index("--run-root")+1]


def test_paired_export_matches_across_arms_and_rejects_tampering(tmp_path):
    with patch.object(sys, "path", [str(ROOT/"cmd-dpo/scripts"), str(ROOT/"scripts"), *sys.path]):
        import prepare_rtmed
        import preflight_matrix
    client = SimpleNamespace(model="mock", base_url="mock")
    world = synthesis.build_instance(0)
    pair = synthesis.make_pair(world, random.Random(0))
    assert pair
    responses = ["Make a plan.", pair["rejected"]["text"]] + [
        "<rationale>Repair the plan.</rationale>" + pair["chosen"]["text"]] * 2
    with patch("common.tongyi_judge.cached_complete", side_effect=responses) as api:
        result = prepare_rtmed.run(tmp_path, (2,0), client, mode="paired", targets=(1,0))
        assert result["target_reached"] and api.call_count == 4
    rewrite = tmp_path/"rewrite"/"pairs.jsonl"
    with patch.object(preflight_matrix, "check_dataset"):
        preflight_matrix.check_paired(tmp_path)
        record = json.loads(rewrite.read_text(encoding="utf-8"))
        record["query"] = "Different input"
        rewrite.write_text(json.dumps(record), encoding="utf-8")
        with pytest.raises(ValueError, match="Different paired draft"):
            preflight_matrix.check_paired(tmp_path)


def test_full_budget_boundaries_and_missing_manifest(tmp_path):
    with patch.object(sys, "path", [str(ROOT/"scripts"), *sys.path]):
        import run_reproduction
        import preflight_matrix
    with pytest.raises(ValueError):
        run_reproduction.build_plan("a800", [0], ["cmdpo"], "infer", "hf", paired_editors=True)
    with pytest.raises(FileNotFoundError):
        preflight_matrix.check_dataset(tmp_path)
    assert len(supervised_window(15000, 468, 32, 1)) == 24
