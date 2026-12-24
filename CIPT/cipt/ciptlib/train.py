"""CIPT planner 训练（LoRA）。两阶段：先 SFT 预热 planner，再以 SFT checkpoint 为 frozen reference 做 CIPT。

compiler 冻结后才训练 planner；planner 的输入约束可用 gold 或 compiler 预测（后者只保留干预被正确表示的样本）。
"""
from __future__ import annotations

import math
import time
from collections import defaultdict
from pathlib import Path

import torch

from cmdpo.data import collate, prompt_ids
from cmdpo.train import _supervised_head
from cmdpo.objective import PAPER as CM_PAPER, sequence_logps, sft_loss
from common.logging_utils import RunLogger
from common.runtime import autocast
from common.modeling import enable_gradient_checkpointing, load_causal_lm, load_peft, no_cache, trainable_parameters
from common.training import epoch_slice, epoch_window, finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .objective import cipt_loss
from .pairs import planner_context, load_world
from .edits import script_text
from .world import valid_constraint




PLANNER_SYSTEM = "You are the workflow planner."
COMPILER_SYSTEM = "You are the constraint compiler."


def encode(tok, prompt: str, target: str, max_len: int, system: str = PLANNER_SYSTEM) -> dict | None:
    p = prompt_ids(tok, system, prompt)
    r = tok(target, add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
    if len(p) + len(r) > max_len:
        return None
    return {"input_ids": p + r, "labels": [-100] * len(p) + r, "response_mask": [0] * len(p) + [1] * len(r)}


def _logps(cfg, model, tok, device, specs: list[tuple[str, str]], max_len: int, micro: int = 2) -> list[torch.Tensor]:
    """specs: [(prompt, target)] → 逐样本 response log-prob；任何样本因超长被丢弃都视为配置错误。"""
    out = []
    for i in range(0, len(specs), micro):
        exs = [e for e in (encode(tok, p, t, max_len) for p, t in specs[i:i + micro]) if e is not None]
        if len(exs) != len(specs[i:i + micro]):
            raise RuntimeError(f"{len(specs[i:i + micro]) - len(exs)} 条样本超过 max_len={max_len}，请调大设备配置的 max_len")
        b = collate(exs, tok.pad_token_id)
        b = {k: v.to(device) for k, v in b.items()}
        with autocast(cfg, device), no_cache(model):
            out.extend(sequence_logps(*_supervised_head(model, b)).unbind())
    return out


def _sft_batch_loss(cfg, model, tok, device, examples, max_len, accum):
    exs = [e for e in (encode(tok, p, t, max_len) for p, t in examples) if e is not None]
    if len(exs) != len(examples):
        raise ValueError("Overlength planner SFT example")
    if not exs:
        return None
    b = collate(exs, tok.pad_token_id)
    b = {k: v.to(device) for k, v in b.items()}
    with autocast(cfg, device), no_cache(model):
        return sft_loss(*_supervised_head(model, b)) / accum


def run_planner_sft(cfg, *, records, run_dir: str, steps: int | None = None, log: RunLogger | None = None,
                    seed: int = 0, constraints: str = "predicted", lr: float | None = None) -> dict:
    """Stage 1: SFT on the same certified contexts as the preference stage."""
    examples = planner_examples(records, constraints)
    if not examples:
        raise ValueError("No retained planner SFT examples; inspect retention.json instead of using gold")
    model, tok = load_causal_lm(cfg, "cipt.planner", lora_train_key="cipt")
    device = cfg.resolve_device()
    model.to(device).train()
    enable_gradient_checkpointing(model)
    tcfg = cfg.get("train.cipt")
    per, accum = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"])
    total = steps or int(cfg.get("demo.steps", default=0)) or CM_PAPER["epochs_sft"] * math.ceil(len(examples) / (per * accum))
    lr = (lr or CM_PAPER["lr_sft"]) * cfg.lr_scale("cipt")
    opt = make_optimizer(trainable_parameters(model), lr)
    sch = warmup_constant(opt, int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, model, opt, sch)
    log = log or RunLogger("cipt_sft", cfg.path("log_dir"), {"steps": total, "device": cfg.name, "seed": seed,
                                                           "constraints": constraints, "lr": lr, "n_pairs": len(records)})
    step, t0 = start, time.time()
    while step < total:
        window = epoch_window(len(examples), step, per * accum, seed)
        losses = []
        for mb in range(accum):
            loss = _sft_batch_loss(cfg, model, tok, device, [examples[i] for i in window[mb * per:(mb + 1) * per]], tcfg["max_len"], accum)
            if loss is None:
                continue
            loss.backward()
            losses.append(loss.item() * accum)
        if not losses:
            raise RuntimeError("No usable planner SFT examples; check max_len")
        if len(losses) != accum:
            for p in trainable_parameters(model):
                if p.grad is not None:
                    p.grad.mul_(accum / len(losses))
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=sum(losses) / max(1, len(losses)), grad_norm=gn, time=round(time.time() - t0, 1))
        if step % min(50, max(1, total // 10)) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}


def context_constraints(r: dict, constraints: str, form: str, which: str) -> list[dict] | None:
    """None means compilation failed. Predicted mode has no oracle fallback."""
    if constraints not in ("gold", "predicted"):
        raise ValueError(f"Unknown constraint source: {constraints}")
    if form == "unconstrained":
        if constraints == "gold":
            return []
        pred = r.get("pred", {})
        if not pred.get("c_N_unconstrained_valid"):
            return None
        cs = pred.get("c_N_unconstrained")
        return cs if isinstance(cs, list) and all(valid_constraint(c, load_world(r)) for c in cs) else None
    if constraints == "predicted" and r.get("pred", {}).get(f"c_{which}_{form}_valid") is False:
        return None
    cs = r[f"c_{which}"] if constraints == "gold" else r.get("pred", {}).get(f"c_{which}_{form}")
    if not isinstance(cs, list) or (constraints == "predicted" and not cs):
        return None
    return cs if all(valid_constraint(c, load_world(r)) for c in cs) else None


def pair_specs(r: dict, constraints: str) -> list[tuple[str, str]]:
    """Expand each pair into explicit/implicit contexts; compiler failures fail closed."""
    c0, c1 = [context_constraints(r, constraints, "explicit", k) for k in ("0", "1")]
    i0, i1 = [context_constraints(r, constraints, "implicit", k) for k in ("0", "1")]
    if any(c is None for c in (c0, c1, i0, i1)):
        raise ValueError(f"Missing or invalid compiler predictions for {r['id']}; run retained_pairs first")
    a, b = script_text(r, "a"), script_text(r, "b")
    return [(planner_context(r, "0", r["request_0_explicit"], c0), a), (planner_context(r, "0", r["request_0_explicit"], c0), b),
            (planner_context(r, "1", r["request_1_explicit"], c1), a), (planner_context(r, "1", r["request_1_explicit"], c1), b),
            (planner_context(r, "0", r["request_0_implicit"], i0), a), (planner_context(r, "0", r["request_0_implicit"], i0), b),
            (planner_context(r, "1", r["request_1_implicit"], i1), a), (planner_context(r, "1", r["request_1_implicit"], i1), b)]


def planner_examples(records: list[dict], constraints: str = "predicted") -> list[tuple[str, str]]:
    """Balanced z0/z1 targets for both views, with no implicit oracle warmup.

    Keep both forms even when their contexts coincide: each pair has four examples
    and equal weight, matching the average over views in run_cipt.
    """
    return [specs[i] for r in records for specs in [pair_specs(r, constraints)] for i in (0, 3, 4, 7)]


def batch_specs(batch: list[dict], constraints: str) -> tuple[list, list]:
    """兼容分析工具的 mini-batch (all_specs, explicit_ref_specs)，训练按 view 单独前向。
    all_specs：每样本 8 项展平；
    ref_specs：每样本的前 4 项（显式 z_0/z_1 的 a、b）按样本对齐展平——
    reference 只参与 Eq.5/Eq.6 的四项，隐式请求的四项（第 5–8 项）不需要 reference。
    注意不能对展平后的 all_specs 截前缀 4×len(batch)：batch>1 时前缀会跨样本混入隐式项。"""
    per_sample = [pair_specs(r, constraints) for r in batch]
    return [s for ss in per_sample for s in ss], [s for ss in per_sample for s in ss[:4]]


def intervention_window(records: list[dict], step: int, span: int, seed: int = 0) -> list[int]:
    """§2.3: independently traverse strict/necessity pools with equal weights.

    Each pool has its own deterministic epoch cursor.  The caller sizes the run
    from the larger pool, so a full training epoch covers every member of both
    pools at least once (the smaller pool naturally repeats).
    """
    pools = [[i for i, r in enumerate(records) if (r.get("reversal") == "necessity") == necessity]
             for necessity in (False, True)]
    if not all(pools):
        return epoch_window(len(records), step, span, seed)
    start = step * span
    assignments = [(start + j) % 2 for j in range(span)]
    cursors = [(start + 1) // 2, start // 2]
    streams = [iter(epoch_slice(len(pool), cursors[k], assignments.count(k), seed + k))
               for k, pool in enumerate(pools)]
    return [pools[k][next(streams[k])] for k in assignments]


def run_cipt(cfg, *, records, sft_dir: str, run_dir: str, steps: int | None = None, use_pair: bool = True, use_flip: bool = True,
             use_inv: bool = True, constraints: str = "gold", label: str = "cipt", log: RunLogger | None = None,
             beta: float | None = None, mu: float | None = None, lam_flip: float | None = None,
             lam_inv: float | None = None, seed: int = 0, lam_sft: float = 0.1, method: str = "cipt") -> dict:
    """Stage 2: pair + flip on canonical edit scripts (Eq.5–7).

    Canonical-only context omits wording invariance as permitted by §2.3;
    use_inv remains a compatibility parameter and cannot enable that term.
    """
    from .objective import DEFAULTS
    from .controls import margin_loss, random_negatives, self_cc_step
    if method not in ("cipt", "cm_dpo", "random_dpo", "self_cc_opd", "dpo"):
        raise ValueError(method)
    if method != "cipt":
        use_flip, lam_sft = False, 0.0
    if not records:
        raise ValueError("No retained training pairs; inspect retention.json instead of training on gold")
    # Proposal §2.3: canonical-only planner has no wording/evidence input.
    use_inv = False
    if lam_inv not in (None, 0):
        raise ValueError("Canonical-only planner has no invariance term (proposal §2.3); omit --lam-inv")
    kw = {k: v for k, v in {"beta": beta, "mu": mu, "lam_flip": lam_flip, "lam_inv": lam_inv}.items() if v is not None}
    tcfg = cfg.get("train.cipt")
    device = cfg.resolve_device()
    policy, tok = load_peft(cfg, "cipt.planner", sft_dir, trainable=True)
    reference, _ = load_peft(cfg, "cipt.planner", sft_dir, trainable=False)
    policy.to(device).train()
    enable_gradient_checkpointing(policy)
    reference.to(device).eval()
    per, accum, max_len = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"]), int(tcfg["max_len"])
    if steps is not None or int(cfg.get("demo.steps", default=0)):
        total = steps or int(cfg.get("demo.steps", default=0))
    else:
        span = per * accum
        pools = [sum(r.get("reversal") == "necessity" for r in records),
                 sum(r.get("reversal") != "necessity" for r in records)]
        # Equal weighting consumes ceil(span/2) examples from each pool per step.
        # Use the larger pool to define an epoch, avoiding the old ~2/3 strict
        # coverage when the necessity pool is smaller.
        per_pool = max(1, span // 2)
        total = CM_PAPER["epochs_dpo"] * math.ceil(max(pools) / per_pool)
    if method == "self_cc_opd":
        from ccopd.reward import PAPER as CC_PAPER
        opt = make_optimizer(trainable_parameters(policy), CC_PAPER["lr"], weight_decay=CC_PAPER["weight_decay"])
    else:
        opt = make_optimizer(trainable_parameters(policy), CM_PAPER["lr_dpo"] * cfg.lr_scale("cipt"))
    sch = warmup_constant(opt, 0 if method == "self_cc_opd" else int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, policy, opt, sch)
    log = log or RunLogger("cipt_" + label, cfg.path("log_dir"), {"steps": total, "device": cfg.name, "seed": seed,
                                                                   "method": method, "lam_sft": lam_sft,
                                                                   "use_pair": use_pair, "use_flip": use_flip,
                                                                   "use_inv": use_inv, "constraints": constraints,
                                                                   "beta": kw.get("beta", DEFAULTS["beta"]), "mu": kw.get("mu", DEFAULTS["mu"]),
                                                                   "lam_flip": kw.get("lam_flip", DEFAULTS["lam_flip"]),
                                                                   "lam_inv": 0, "planner_input": "canonical_only",
                                                                   "sampling": "strict_necessity_equal_pools",
                                                                   "necessity_count": sum(r.get("reversal") == "necessity" for r in records)})
    step, t0 = start, time.time()
    while step < total:
        window = intervention_window(records, step, per * accum, seed)
        if method == "self_cc_opd":
            loss, tokens = self_cc_step(cfg, policy, reference, tok, [records[i] for i in window], constraints, step)
            gn = finish_step(opt, sch)
            step += 1
            log.log(step, loss=loss, tokens=tokens, grad_norm=gn, time=round(time.time() - t0, 1))
            if step % min(50, max(1, total // 10)) == 0 or step == total:
                save_checkpoint(run_dir, policy, opt, sch, step)
            continue
        agg, n_samples, n_mb = defaultdict(float), 0, 0
        for mb in range(accum):
            batch = [records[i] for i in window[mb * per:(mb + 1) * per]]
            if not batch:
                continue
            # Train both compiler views. Identical canonical inputs are deduplicated;
            # each original pair keeps the same total weight regardless of view count.
            for r in batch:
                specs = pair_specs(r, constraints)
                views = [specs[:4]] if specs[:4] == specs[4:] else [specs[:4], specs[4:]]
                sample_stats = defaultdict(float)
                for form, view in zip(("explicit", "implicit"), views):
                    cs = [context_constraints(r, constraints, form, k) for k in ("0", "1")]
                    if method == "random_dpo":
                        view = random_negatives(r, cs, view, seed)
                    with torch.no_grad():
                        ref_lp = _logps(cfg, reference, tok, device, view, max_len)
                    pol_lp = _logps(cfg, policy, tok, device, view, max_len)
                    pa0, pb0, pa1, pb1 = pol_lp
                    ra0, rb0, ra1, rb1 = ref_lp
                    o = cipt_loss(pa0, pb0, pa1, pb1, ra0, rb0, ra1, rb1,
                                  use_pair=use_pair, use_flip=use_flip, use_inv=False, lam_sft=lam_sft, **kw)
                    if method == "cm_dpo":
                        o["loss"] = margin_loss(r, cs, pol_lp, ref_lp)
                        o["l_pair"] = o["loss"]
                    (o["loss"] / (accum * len(batch) * len(views))).backward()
                    for kk in ("loss", "l_pair", "l_flip", "l_inv", "l_sft", "flip_rate"):
                        sample_stats[kk] += float(o[kk].detach()) / len(views)
                for kk, value in sample_stats.items():
                    agg[kk] += value
                n_samples += 1
            n_mb += 1
        if n_mb == 0:
            raise RuntimeError("本步没有任何可用样本")
        if n_mb != accum:
            scale = accum / n_mb
            for p in trainable_parameters(policy):
                if p.grad is not None:
                    p.grad.mul_(scale)
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, **{kk: v / max(1, n_samples) for kk, v in agg.items()}, grad_norm=gn, time=round(time.time() - t0, 1))
        if step % min(50, max(1, total // 10)) == 0 or step == total:
            save_checkpoint(run_dir, policy, opt, sch, step)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}


def evaluate_planner(cfg, model, tok, records, constraints: str = "gold", strict: bool = False) -> dict:
    """Mechanism metric: score two canonical edits, separately for both request forms.

    Primary rates use every held-out pair. strict is a deprecated compatibility
    argument: predicted evaluation always fails closed and never falls back to gold.
    """
    device = cfg.resolve_device()
    model.eval()
    forms, rows = {}, []
    for form in ("explicit", "implicit"):
        stats = {"acc_0": 0, "acc_1": 0, "both": 0, "n": 0}
        pools = defaultdict(lambda: {"both": 0, "n_total": 0})
        for r in records:
            pool = pools[r.get("reversal", "strict_feasibility")]
            pool["n_total"] += 1
            c0, c1 = [context_constraints(r, constraints, form, k) for k in ("0", "1")]
            row = {"id": r.get("id"), "kind": r.get("kind"), "form": form, "reversal": r.get("reversal")}
            if c0 is None or c1 is None:
                rows.append({**row, "compile_failure": True, "both": False})
                continue
            a, b = script_text(r, "a"), script_text(r, "b")
            specs = [(planner_context(r, k, r[f"request_{k}_{form}"], cs), t)
                     for k, cs in (("0", c0), ("1", c1)) for t in (a, b)]
            with torch.no_grad():
                lp = _logps(cfg, model, tok, device, specs, int(cfg.get("train.cipt.max_len")))
            ok0, ok1 = bool(lp[0] > lp[1]), bool(lp[3] > lp[2])
            rows.append({**row, "compile_failure": False, "both": ok0 and ok1,
                         "margin_0": float(lp[0] - lp[1]), "margin_1": float(lp[3] - lp[2])})
            stats["acc_0"] += int(ok0)
            stats["acc_1"] += int(ok1)
            stats["both"] += int(ok0 and ok1)
            stats["n"] += 1
            pool["both"] += int(ok0 and ok1)
        total, n = len(records), stats["n"]
        forms[form] = {k: stats[k] / max(1, total) for k in ("acc_0", "acc_1", "both")}
        forms[form].update({"both_all": forms[form]["both"], "n": n, "n_total": total,
                            "n_compile_failure": total - n, "compile_coverage": n / max(1, total),
                            "conditional_both": stats["both"] / max(1, n),
                            "by_reversal": {k: {**v, "both_all": v["both"] / max(1, v["n_total"])} for k, v in pools.items()}})
    return {**forms["explicit"], "forms": forms, "metric": "candidate_preference", "rows": rows, "oracle_fallback": False}
