"""Offline comparison with the bundled upstream functions, without importing Ray/verl."""
import ast
import hashlib
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT/"cc-opd"), str(ROOT/"cmd-dpo")]
from ccopd.hir import build_cf_instruction, _normalize_inline_seam
from ccopd.reward import PAPER, cc_opd_reward, loo_delta

REF = ROOT / "third_party/cc_opd/code/verl/trainer/ppo"


def reference(file, name):
    path = REF / file
    parsed = ast.parse(path.read_text(encoding="utf8"))
    nodes = [n for n in parsed.body if
             (isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "").startswith("_INLINE_REMOVE_"))
             or (isinstance(n, ast.FunctionDef) and n.name in {name, "_normalize_inline_seam"})]
    scope = dict(torch=torch, re=re)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), scope)
    return scope[name]


def compare_reward():
    official = reference("core_algos.py", "compute_opd_advantage")
    rng = torch.Generator().manual_seed(5090)
    cases = 0
    for k in (5, 7, 17):
        full, student = [-7*torch.rand(8, 113, generator=rng) for _ in range(2)]
        counterfactuals = [-7*torch.rand(8, 113, generator=rng) for _ in range(k)]
        mask = (torch.arange(113)[None, :] < torch.tensor([0, 1, 13, 35, 62, 73, 110, 113])[:, None]).float()
        delta = loo_delta(full, counterfactuals)
        for enabled in (False, True):
            batch = dict(responses=torch.zeros_like(mask), old_log_probs=student, ref_log_prob=full,
                         attention_mask=torch.cat([torch.ones(8, 5), mask], dim=1),
                         cc_delta_log_probs=sum(full-cf for cf in counterfactuals))
            adv, _ = official(SimpleNamespace(batch=batch), cc_enabled=enabled, cc_lambda=2.0,
                              cc_delta_clip=5.0)
            ours = cc_opd_reward(student, full, delta, mask, enabled=enabled)
            torch.testing.assert_close(ours["advantages"], adv, rtol=0, atol=0)
            torch.testing.assert_close(ours["rewards"], batch["token_level_rewards"], rtol=0, atol=0)
            cases += mask.numel()
    return cases


def compare_prompts(path):
    official = reference("cc_opd.py", "build_cf_instruction")
    matched = prompts = 0
    diffs = []
    with path.open(encoding="utf8") as f:
        for line in f:
            r = json.loads(line)
            prompts += 1
            for idx, criterion in enumerate(r["criteria"]):
                inputs = (r["prompt"], r["criteria"], idx)
                ours = build_cf_instruction(*inputs)
                if not ours or ours == r["prompt"]:
                    raise ValueError(f"Empty or unchanged LOO input {r['id']}/{idx}")
                try:
                    ref = official(*inputs)
                except ValueError:
                    reason = "reference rejected input"
                else:
                    if ours == ref:
                        matched += 1
                        continue
                    reason = "different removed span"
                    base, sep, _ = r["prompt"].rpartition("\n\nConstraints:\n")
                    # Verify the example is intact, including its copy of the same rubric.
                    expected = base + sep + "\n".join("- " + (t if j != idx else "")
                                                      for j, t in enumerate(r["criteria"]))
                    if (r["kind"] == "constraint_table" and sep and
                            0 <= base.find(criterion) < base.rfind("**Question**:") and
                            ours == _normalize_inline_seam(expected)):
                        reason = "first occurrence is in an earlier example"
                diffs.append(dict(id=r["id"], index=idx, reason=reason,
                                  trailing_whitespace=criterion != criterion.rstrip()))
    return dict(prompts=prompts, total=matched+len(diffs), exact=matched, differences=diffs,
                affected_rows=len({r["id"] for r in diffs}),
                unexplained=sum(r["reason"] != "first occurrence is in an earlier example" for r in diffs),
                train_sha256=hashlib.sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    report = compare_prompts(ROOT/"data/processed/rtx5090_v1/ccopd/train.jsonl")
    report["reward_positions_including_padding"] = compare_reward()
    report["defaults"] = {k: PAPER[k] for k in ("lam", "c", "rho", "clip_ratio", "lr")}
    print(json.dumps(report, indent=2))
    if report["unexplained"] or not report["exact"]:
        raise SystemExit(1)
