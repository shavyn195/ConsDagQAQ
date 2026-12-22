"""Compiler q_φ(C|x,w)（LoRA）：把自然语言请求编译成类型化约束。

- 训练：在 gold 谓词标签上做 LoRA SFT（Eq.2，L_comp = −E log q_φ(y|x,w)），显式与隐式请求都训练；
- 预测：greedy 生成 JSON 约束列表，严格解析，失败返回空列表（不做 LLM 重解析）；
- 过滤：planner 的样本只有在"干预约束及其参数被正确表示"时才保留（§2.2）。
"""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

import torch

from cmdpo.data import collate, prompt_ids, read_jsonl, write_jsonl
from cmdpo.objective import sft_loss
from cmdpo.schema import split_trace
from common.logging_utils import RunLogger
from common.modeling import enable_gradient_checkpointing, load_causal_lm, no_cache, trainable_parameters
from common.training import epoch_window, finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .pairs import compiler_context
from common.runtime import autocast
from .train import COMPILER_SYSTEM, encode


def compiler_examples(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        for key in ("request_0_explicit", "request_1_explicit", "request_0_implicit", "request_1_implicit"):
            cs = r["c_0"] if key.startswith("request_0") else r["c_1"]
            out.append({"prompt": compiler_context(r, r[key]), "target": json.dumps(cs), "pair_id": r["id"]})
    return out


def run_compiler(cfg, *, records, run_dir: str, steps: int | None = None, log: RunLogger | None = None,
                 seed: int = 0) -> dict:
    model, tok = load_causal_lm(cfg, "cipt.compiler", lora_train_key="cipt")
    device = cfg.resolve_device()
    model.to(device).train()
    enable_gradient_checkpointing(model)
    tcfg = cfg.get("train.cipt")
    examples = compiler_examples(records)
    total = steps or int(cfg.get("demo.steps", default=0)) or 3 * len(examples) // (tcfg["per_device_batch"] * tcfg["grad_accum"]) + 1
    lr = 2e-5 * cfg.lr_scale("cipt")
    opt = make_optimizer(trainable_parameters(model), lr)
    sch = warmup_constant(opt, int(0.03 * total), total)
    run_dir = Path(run_dir)
    start = load_checkpoint(run_dir, model, opt, sch)
    log = log or RunLogger("cipt_compiler", cfg.path("log_dir"), {"steps": total, "device": cfg.name, "seed": seed})
    per, accum = int(tcfg["per_device_batch"]), int(tcfg["grad_accum"])
    step, t0 = start, time.time()
    while step < total:
        window = epoch_window(len(examples), step, per * accum, seed)
        losses, n_mb = [], 0
        for mb in range(accum):
            batch = []
            for idx in window[mb * per:(mb + 1) * per]:
                ex = encode(tok, examples[idx]["prompt"], examples[idx]["target"], tcfg["max_len"], system=COMPILER_SYSTEM)
                if ex:
                    batch.append(ex)
            if not batch:
                continue
            b = collate(batch, tok.pad_token_id)
            b = {k: v.to(device) for k, v in b.items()}
            with autocast(cfg, device), no_cache(model):
                logits = model(input_ids=b["input_ids"], attention_mask=b["attention_mask"]).logits
                loss = sft_loss(logits, b["labels"], b["response_mask"]) / accum
            loss.backward()
            losses.append(loss.item() * accum)
            n_mb += 1
        if n_mb == 0:
            raise RuntimeError("本步没有任何可用样本（检查 max_len 是否小于 compiler prompt+target 长度）")
        if n_mb != accum:
            scale = accum / n_mb
            for p in trainable_parameters(model):
                if p.grad is not None:
                    p.grad.mul_(scale)
        gn = finish_step(opt, sch)
        step += 1
        log.log(step, loss=sum(losses) / max(1, len(losses)), grad_norm=gn, time=round(time.time() - t0, 1))
        if step % max(1, total // 10) == 0 or step == total:
            save_checkpoint(run_dir, model, opt, sch, step)
    log.close()
    return {"steps": step, "run_dir": str(run_dir)}


@torch.no_grad()
def predict(cfg, model, tok, records: list[dict]) -> dict:
    """返回 {pair_id: {"c_0": [...], "c_1": [...]}}；解析失败记为 []。"""
    from cmdpo.evaluate import generate as _gen  # 复用 greedy 批量解码
    device = cfg.resolve_device()
    model.eval()
    keys, enc_list = [], []
    for r in records:
        for key, c in (("request_0_explicit", "c_0"), ("request_1_explicit", "c_1"),
                       ("request_0_implicit", "c_0"), ("request_1_implicit", "c_1")):
            keys.append((r["id"], c, "implicit" if "implicit" in key else "explicit"))
            enc_list.append(prompt_ids(tok, "You are the constraint compiler.", compiler_context(r, r[key])))
    bs = int(cfg.get("inference.decode.eval_batch", default=4))
    outs = []
    tok.padding_side = "left"
    for i in range(0, len(enc_list), bs):
        enc = tok.pad({"input_ids": enc_list[i:i + bs]}, padding=True, return_tensors="pt")
        enc = {k: v.to(device) for k, v in enc.items()}
        gen = model.generate(**enc, max_new_tokens=int(cfg.get("inference.compiler_max_new_tokens", default=256)), do_sample=False,
                            pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
        outs.extend(tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True))
    preds = {}
    for (pid, c, form), text in zip(keys, outs):
        preds.setdefault(pid, {})[f"{c}_{form}"] = parse_constraints(text)
    return preds


_CONSTRAINT_FIELDS = {"budget": ("value",), "deadline": ("value",), "forbid": ("tool",), "must_use": ("tool",),
                      "ordering": ("first", "second"), "data_policy": ("level",), "role": ("value",)}


def _valid_constraint(c) -> bool:
    """必填字段 / 数值类型 / 枚举值校验：缺参数的 {"type":"budget"} 不得通过（否则可行性与 LOO 判定漏检）。"""
    from .world import LEVEL_ORDER, ROLE_ORDER
    if not isinstance(c, dict) or c.get("type") not in _CONSTRAINT_FIELDS:
        return False
    t = c["type"]
    if any(k not in c for k in _CONSTRAINT_FIELDS[t]):
        return False
    if t in ("budget", "deadline"):
        return isinstance(c["value"], (int, float)) and not isinstance(c["value"], bool) and c["value"] >= 0
    if t == "data_policy":
        return c["level"] in LEVEL_ORDER
    if t == "role":
        return c["value"] in ROLE_ORDER
    return all(isinstance(c[k], str) and c[k] for k in _CONSTRAINT_FIELDS[t])


def parse_constraints(text: str) -> list:
    body = split_trace(text)[1]
    s, e = body.find("["), body.rfind("]")
    if s == -1 or e == -1:
        return []
    try:
        obj = json.loads(body[s:e + 1])
    except json.JSONDecodeError:
        return []
    return [c for c in obj if _valid_constraint(c)] if isinstance(obj, list) else []


def compiler_metrics(records: list[dict], preds: dict) -> dict:
    """compiler 相对 gold 的精确率/召回率（按约束逐条统计）。"""
    tp = fp = fn = 0
    exact = {"explicit": [0, 0], "implicit": [0, 0]}
    for r in records:
        for c, form in (("c_0", "explicit"), ("c_1", "explicit"), ("c_0", "implicit"), ("c_1", "implicit")):
            gold = r[c]
            pred = preds.get(r["id"], {}).get(f"{c}_{form}", [])
            gold_set = {json.dumps(x, sort_keys=True) for x in gold}
            pred_set = {json.dumps(x, sort_keys=True) for x in pred}
            tp += len(gold_set & pred_set)
            fp += len(pred_set - gold_set)
            fn += len(gold_set - pred_set)
            exact[form][0] += int(gold_set == pred_set)
            exact[form][1] += 1
    return {"precision": tp / max(1, tp + fp), "recall": tp / max(1, tp + fn), "exact_match": exact}


def retained_pairs(records: list[dict], preds: dict) -> tuple[list[dict], dict]:
    """§2.2：仅在干预约束及其参数被正确表示、且预测约束下 Eq.4 四个反转条件仍由执行器复验成立时保留。
    非干预的干扰约束预测错了不单独作为门槛，但若它使 a/b 的可行性关系翻转，则说明预测输入与标签矛盾，丢弃。"""
    from .pairs import load_world
    from .world import feasible
    keep, stats = [], {"total": len(records), "compiler_mismatch": 0, "reversal_broken": 0}
    for r in records:
        p = preds.get(r["id"], {})
        iv = r.get("intervention", {})
        c0, c1 = p.get("c_0_explicit") or [], p.get("c_1_explicit") or []
        ok0 = iv.get("before") in c0
        ok1 = iv.get("after") in c1
        # 隐式预测非空时同样必须表示干预约束（proposal §2.1：xE/xI 共享 canonical 谓词），
        # 否则训练中的隐式输入与标签矛盾——此前只查显式，隐式全错也能通过
        i0, i1 = p.get("c_0_implicit"), p.get("c_1_implicit")
        impl_ok0 = not i0 or iv.get("before") in i0
        impl_ok1 = not i1 or iv.get("after") in i1
        if not (ok0 and ok1 and impl_ok0 and impl_ok1):
            stats["compiler_mismatch"] += 1
            continue
        w = load_world(r)
        if not (feasible(w, r["a"], c0) and not feasible(w, r["b"], c0)
                and feasible(w, r["b"], c1) and not feasible(w, r["a"], c1)):
            stats["reversal_broken"] += 1
            continue
        keep.append(r)
    stats["discard_rate"] = round(1 - len(keep) / max(1, len(records)), 4)
    return keep, stats
