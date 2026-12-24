"""Same-workflow controls. Every policy sees the frozen compiler's canonical contexts."""
import json
import random
import torch
from cmdpo.objective import cm_dpo_loss
from .edits import canonical_script
from .pairs import load_world, _candidate_pool, planner_context
from .world import constraint_ok, feasible


def margin_loss(row, cs, policy, ref):
    """Workflow CM adaptation: binary violations, uniform weights, no soft attributes.

    Necessity under C0 has two feasible options, hence zero violation margin
    (a plain DPO preference for lower cost in that context).
    """
    w = load_world(row)
    rejected = [row["b"], row["a"]]
    severity = [sum(not constraint_ok(w, g, x) for x in c) / len(c) for c, g in zip(cs, rejected)]
    pc, pr = torch.stack([policy[0], policy[3]]), torch.stack([policy[1], policy[2]])
    rc, rr = torch.stack([ref[0], ref[3]]), torch.stack([ref[1], ref[2]])
    z = torch.zeros_like(pc)
    return cm_dpo_loss(pc, pr, rc, rr, pc.new_tensor(severity), z, z)["loss"] * 2


def random_negatives(row, cs, view, seed):
    """Compare certified winners with independently sampled feasible-function distractors."""
    world = load_world(row)
    fixed = dict(n.rsplit("_", 1) for n in row["baseline"])
    pool, _ = _candidate_pool(world, fixed)
    result = list(view)
    for i, (constraints, index) in enumerate(zip(cs, (1, 2))):
        winner_cost = row["d_a" if i == 0 else "d_b"]
        candidates = [g for g, d in pool if not feasible(world, g, constraints) or d > winner_cost]
        if not candidates:
            raise ValueError("No strictly lower ranked random negative")
        g = random.Random(f"{seed}:{row['id']}:{i}").choice(candidates)
        script = canonical_script(world, row["baseline"], g)
        result[index] = (view[index][0], json.dumps(script, sort_keys=True))
    return result


def rollout_context(row, constraints):
    """Remove exactly one request predicate. Preserve G0, catalogue and trusted system policy."""
    return {"prompt": planner_context(row, "", "", constraints), "criteria": constraints,
            "cf_prompts": [planner_context(row, "", "", constraints[:i] + constraints[i+1:])
                           for i in range(len(constraints))]}


def self_cc_step(cfg, policy, reference, tok, records, source, step):
    """Self-CC-OPD from frozen planner SFT. One on-policy PPO update per paired batch."""
    from ccopd.ppo import rollout, teacher_signal, _student_logps
    from ccopd.reward import cc_opd_reward, ppo_policy_loss
    from .train import context_constraints
    rows = []
    for i, r in enumerate(records):
        form = ("explicit", "implicit")[(i + step) % 2]
        for k in ("0", "1"):
            rows.append(rollout_context(r, context_constraints(r, source, form, k)))
    n = int(cfg.get("train.cc_opd.rollouts_per_prompt"))
    micro = int(cfg.get("train.cc_opd.micro_batch"))
    samples = rollout(cfg, policy, tok, rows, n, max_new_tokens=int(cfg.get("inference.edit_max_new_tokens", default=128)))
    if len(samples) != n * len(rows):
        raise RuntimeError("Dropped workflow rollouts")
    pad = tok.pad_token_id
    old = _student_logps(cfg, policy, samples, micro, pad, grad=False)
    teacher = teacher_signal(cfg, reference, tok, samples)
    total = sum(len(s["response_ids"]) for s in samples)
    loss_value = 0.
    policy.train()
    # Both old and new log probabilities must be computed without dropout.
    for m in policy.modules():
        if isinstance(m, torch.nn.Dropout):
            m.eval()
    for i in range(0, len(samples), micro):
        chunk = samples[i:i+micro]
        new = _student_logps(cfg, policy, chunk, micro, pad, grad=True)
        partial = 0.
        for j, logp in enumerate(new, i):
            mask = torch.ones_like(logp)
            adv = cc_opd_reward(old[j], teacher["full_lp"][j].to(logp.device),
                                teacher["delta"][j].to(logp.device), mask)["advantages"]
            out = ppo_policy_loss(logp, old[j], adv, mask)
            partial = partial + out["loss"] * len(logp) / total
        partial.backward()
        loss_value += float(partial.detach())
    return loss_value, total
