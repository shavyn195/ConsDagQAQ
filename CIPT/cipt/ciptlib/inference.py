"""Generate edits, apply to G0, verify independently, then select or abstain (§2.4)."""
from __future__ import annotations

import math
import torch

from cmdpo.data import prompt_ids
from .edits import apply_edits, parse_script
from .pairs import load_world, planner_context
from .train import PLANNER_SYSTEM, _logps, context_constraints
from .world import feasible


def evaluate_symbolic(records, constraints="predicted"):
    """Two nonlearned controls on the same split and compiler predictions.

    Search uses only the catalogue, proposal and visible constraints. It checks
    the full support of the bounded proposal generator, not the a/b labels.
    """
    from .pairs import _candidate_pool
    all_rows = []
    for rec in records:
        world = load_world(rec)
        fixed = dict(tool.rsplit("_", 1) for tool in rec["baseline"])
        pool, _ = _candidate_pool(world, fixed)
        ordered = sorted(pool, key=lambda pair: pair[1])
        for form in ("explicit", "implicit", "unconstrained"):
            for k in (("0",) if form == "unconstrained" else ("0", "1")):
                cs = context_constraints(rec, constraints, form, k)
                row = {"id": rec["id"], "kind": rec["kind"], "form": form, "which": k,
                       "compiled": cs is not None, "n_candidates": len(pool), "checks": 0,
                       "noop": False, "search": False, "accepted": False, "cost": None}
                if cs is not None:
                    for g, cost in ordered:
                        row["checks"] += 1
                        if feasible(world, g, cs):
                            row["accepted"], row["cost"] = True, cost
                            gold = [] if form == "unconstrained" else rec["c_" + k]
                            row["search"] = bool(feasible(world, g, gold))
                            row["noop"] = cost == 0 and row["search"]
                            break
                all_rows.append(row)
    forms = {}
    for form in ("explicit", "implicit", "unconstrained"):
        group = [r for r in all_rows if r["form"] == form]
        forms[form] = {"n_total": len(group), **{k: sum(r[k] for r in group)
                       for k in ("noop", "search", "compiled", "accepted", "checks")}}
    return {"metric": "verified_noop_and_bounded_search", "constraints": constraints, "forms": forms, "rows": all_rows}


def select_verified(world: dict, baseline: list[str], constraints: list[dict], candidates: list[tuple[str, float]]) -> dict:
    """Choose minimum edit cost, then maximum likelihood. No feasible candidate => abstain.

    Only compiled constraints are available here; gold is used solely by the evaluator.
    """
    valid = []
    for text, logp in candidates:
        if not math.isfinite(logp):
            raise FloatingPointError("Non-finite edit score")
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


def verify_with_baseline(world, baseline, constraints, candidates):
    """Diagnostic at fixed verification budget K. Spend one check on G0, then at most K-1 edits."""
    if not candidates:
        raise ValueError("A positive verification budget is required")
    # G0 is the unique cost-zero workflow. Its likelihood cannot decide a tie
    # between different workflows. No caller supplies the original gold constraints.
    if feasible(world, baseline, constraints):
        return {"accepted":True, "workflow":list(baseline), "script":[], "edit_cost":0}
    return select_verified(world, baseline, constraints, candidates[:-1])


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
    # Batch identical canonical prompts once, including equal explicit/implicit contexts.
    # No result or prompt cache is shared between models.
    max_len = int(cfg.get("train.cipt.max_len"))
    bs = int(cfg.get("inference.decode.eval_batch", default=4))
    cache, logp_cache = {}, {}
    for form in ("explicit", "implicit", "unconstrained"):
        for r in records:
            for k in (("0",) if form == "unconstrained" else ("0", "1")):
                cs = context_constraints(r, constraints, form, k)
                if cs is not None:
                    cache[planner_context(r, k, "", cs)] = None
    prompts = list(cache)
    for i in range(0, len(prompts), bs):
        group = prompts[i:i + bs]
        encoded = [prompt_ids(tok, PLANNER_SYSTEM, p) for p in group]
        width = max(map(len, encoded))
        if width + max_new + 1 > max_len:
            raise ValueError("Planner generation exceeds max_len; increase configured context budget")
        x = torch.tensor([[tok.pad_token_id] * (width - len(p)) + p for p in encoded], device=device)
        mask = torch.tensor([[0] * (width - len(p)) + [1] * len(p) for p in encoded], device=device)
        gen = model.generate(input_ids=x, attention_mask=mask, max_new_tokens=max_new,
                             do_sample=False, num_beams=candidates, num_return_sequences=candidates,
                             pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
        texts = tok.batch_decode(gen[:, width:], skip_special_tokens=True)
        if len(texts) != len(group) * candidates:
            raise RuntimeError("Wrong number of generated edit scripts")
        for j, prompt in enumerate(group):
            cache[prompt] = texts[j*candidates:(j+1)*candidates]
    for form in ("explicit", "implicit", "unconstrained"):
        counts = {"n_total": 0, "n_compiled": 0, "n_accepted": 0, "n_success": 0, "edit_cost_sum": 0}
        for r in records:
            w = load_world(r)
            for k in (("0",) if form == "unconstrained" else ("0", "1")):
                counts["n_total"] += 1
                cs = context_constraints(r, constraints, form, k)
                row = {"id": r["id"], "form": form, "which": k, "kind": r.get("kind"), "reversal": r.get("reversal")}
                if cs is None:
                    rows.append({**row, "accepted": False, "success": False, "reason": "compile_failure"})
                    continue
                counts["n_compiled"] += 1
                prompt = planner_context(r, k, "", cs)
                texts = cache[prompt]
                # Score the actual generated strings, without access to gold candidates.
                if prompt not in logp_cache:
                    logp_cache[prompt] = ([float(v) for v in _logps(cfg, model, tok, device,
                                          [(prompt, t) for t in texts], max_len)] if len(texts) > 1 else [0.0])
                lps = logp_cache[prompt]
                if len(texts) > 1:
                    row["candidate_logps"] = lps
                result = select_verified(w, r["baseline"], cs, [(t, float(lp)) for t, lp in zip(texts, lps)])
                if len(texts) == 1:
                    result.pop("logp", None)
                gold = [] if form == "unconstrained" else r[f"c_{k}"]
                success = result["accepted"] and feasible(w, result["workflow"], gold)
                counts["n_accepted"] += int(result["accepted"])
                counts["n_success"] += int(success)
                counts["edit_cost_sum"] += result.get("edit_cost", 0)
                rows.append({**row, **result, "success": bool(success), "generated": texts})
        n = max(1, counts["n_total"])
        counts["n_false_accept"] = counts["n_accepted"] - counts["n_success"]
        counts["n_success_noop"] = sum(row["success"] and row.get("edit_cost") == 0 for row in rows if row["form"] == form)
        from .paired_metrics import edit_diagnostics
        forms[form] = {**counts, "edits": edit_diagnostics(records, rows, form), "false_accept_all": counts["n_false_accept"] / n, "success_all": counts["n_success"] / n,
                       "compile_coverage": counts["n_compiled"] / n, "acceptance_all": counts["n_accepted"] / n,
                       "rejection_all": 1 - counts["n_accepted"] / n,
                       "mean_accepted_edit_cost": counts["edit_cost_sum"] / max(1, counts["n_accepted"])}
    return {"metric": "generated_verified_edits", "constraints": constraints, "candidates": candidates,
            "forms": forms, "rows": rows}
