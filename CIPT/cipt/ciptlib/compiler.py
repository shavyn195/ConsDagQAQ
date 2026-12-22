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
from common.training import finish_step, load_checkpoint, make_optimizer, save_checkpoint, warmup_constant
from .pairs import compiler_context
from common.runtime import autocast
from .train import encode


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
    order, step, t0 = list(range(len(examples))), start, time.time()
    while step < total:
        random.Random(step).shuffle(order)
        window = [order[((step - start) * per * accum + i) % len(order)] for i in range(per * accum)]
        losses = []
        for mb in range(accum):
            batch = []
            for idx in window[mb * per:(mb + 1) * per]:
                ex = encode(tok, examples[idx]["prompt"], examples[idx]["target"], tcfg["max_len"])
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


def parse_constraints(text: str) -> list:
    body = split_trace(text)[1]
    s, e = body.find("["), body.rfind("]")
    if s == -1 or e == -1:
        return []
    try:
        obj = json.loads(body[s:e + 1])
    except json.JSONDecodeError:
        return []
    return [c for c in obj if isinstance(c, dict) and "type" in c] if isinstance(obj, list) else []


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
    """§2.2：仅在干预约束及其参数被正确表示时保留（干预约束在 C_0/C_1 的最后一条）；
    非干预的干扰约束预测错了不作为保留门槛——proposal 的过滤标准是"干预及其参数被正确表示"。"""
    keep, stats = [], {"total": len(records), "compiler_mismatch": 0}
    for r in records:
        p = preds.get(r["id"], {})
        iv = r.get("intervention", {})
        ok0 = iv.get("before") in (p.get("c_0_explicit") or [])
        ok1 = iv.get("after") in (p.get("c_1_explicit") or [])
        if ok0 and ok1:
            keep.append(r)
        else:
            stats["compiler_mismatch"] += 1
    stats["discard_rate"] = round(1 - len(keep) / max(1, len(records)), 4)
    return keep, stats
