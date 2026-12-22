"""Generate edits, apply to G0, verify independently, then select or abstain (§2.4)."""
from __future__ import annotations

import torch

from cmdpo.data import prompt_ids
from .edits import apply_edits, parse_script
from .pairs import load_world, planner_context
from .train import PLANNER_SYSTEM, _logps, context_constraints
from .world import feasible


def select_verified(world: dict, baseline: list[str], constraints: list[dict], candidates: list[tuple[str, float]]) -> dict:
    """Choose minimum edit cost, then maximum likelihood. No feasible candidate => abstain.

    Only compiled constraints are available here; gold is used solely by the evaluator.
    """
    valid = []
    for text, logp in candidates:
        try:
            script = parse_script(text)
            workflow = apply_edits(world, baseline, script)
        except (ValueError, TypeError):
            continue
        if feasible(world, workflow, constraints):
            valid.append((len(script), -logp, script, workflow))
    if not valid:
        return {"accepted": False, "reason": "no_verified_candidate"}
    cost, neg_lp, script, workflow = min(valid, key=lambda v: v[:2])
    return {"accepted": True, "script": script, "workflow": workflow, "edit_cost": cost, "logp": -neg_lp}


@torch.no_grad()
def evaluate_generated(cfg, model, tok, records: list[dict], constraints: str = "predicted", candidates: int = 1) -> dict:
    """All-denominator generation metrics; explicit, implicit and unconstrained xN.

    xN removes request constraints but keeps trusted workspace policy. It is evaluated
    once per pair. Model never receives a/b or gold when constraints=predicted.
    """
    if candidates < 1:
        raise ValueError("candidates must be positive")
    model.eval()
    device = cfg.resolve_device()
    rows, forms = [], {}
    max_new = int(cfg.get("inference.edit_max_new_tokens", default=128))
    for form in ("explicit", "implicit", "unconstrained"):
        counts = {"n_total": 0, "n_compiled": 0, "n_accepted": 0, "n_success": 0, "edit_cost_sum": 0}
        for r in records:
            w = load_world(r)
            for k in (("0",) if form == "unconstrained" else ("0", "1")):
                counts["n_total"] += 1
                cs = [] if form == "unconstrained" else context_constraints(r, constraints, form, k)
                row = {"id": r["id"], "form": form, "which": k}
                if cs is None:
                    rows.append({**row, "accepted": False, "success": False, "reason": "compile_failure"})
                    continue
                counts["n_compiled"] += 1
                prompt = planner_context(r, k, "", cs)
                ids = prompt_ids(tok, PLANNER_SYSTEM, prompt)
                if len(ids) + max_new + 1 > int(cfg.get("train.cipt.max_len")):
                    raise ValueError("Planner generation exceeds max_len; increase configured context budget")
                x = torch.tensor([ids], device=device)
                gen = model.generate(input_ids=x, attention_mask=torch.ones_like(x), max_new_tokens=max_new,
                                     do_sample=False, num_beams=candidates, num_return_sequences=candidates,
                                     pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
                texts = tok.batch_decode(gen[:, len(ids):], skip_special_tokens=True)
                # Score the actual generated strings, without access to gold candidates.
                lps = _logps(cfg, model, tok, device, [(prompt, t) for t in texts], int(cfg.get("train.cipt.max_len")))
                result = select_verified(w, r["baseline"], cs, [(t, float(lp)) for t, lp in zip(texts, lps)])
                gold = [] if form == "unconstrained" else r[f"c_{k}"]
                success = result["accepted"] and feasible(w, result["workflow"], gold)
                counts["n_accepted"] += int(result["accepted"])
                counts["n_success"] += int(success)
                counts["edit_cost_sum"] += result.get("edit_cost", 0)
                rows.append({**row, **result, "success": bool(success), "generated": texts})
        n = max(1, counts["n_total"])
        forms[form] = {**counts, "success_all": counts["n_success"] / n,
                       "compile_coverage": counts["n_compiled"] / n, "acceptance_all": counts["n_accepted"] / n,
                       "rejection_all": 1 - counts["n_accepted"] / n,
                       "mean_accepted_edit_cost": counts["edit_cost_sum"] / max(1, counts["n_accepted"])}
    return {"metric": "generated_verified_edits", "constraints": constraints, "candidates": candidates,
            "forms": forms, "rows": rows}
