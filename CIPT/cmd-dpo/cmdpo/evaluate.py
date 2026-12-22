"""评测：greedy 解码（T=0）→ schema 解析 → 符号验证 → PR / DR / S̄（论文 §6.2）。

score_outputs 是纯函数，可用手工构造的 golden case 做单元测试。
"""
from __future__ import annotations

from .data import prompt_ids
from .schema import parse_plan, strip_trace
from .verifier import CONSTRAINTS, soft_score, verify_travel


def score_outputs(records: list[dict], outputs: list[str]) -> dict:
    """每个输出严格按 schema 解析；解析失败计入 PR 分母（视为违反硬约束），不做 LLM 重解析。"""
    n = len(records)
    parsed = feasible = 0
    softs, viol = [], {k: 0 for k in CONSTRAINTS}
    rows = []
    for rec, text in zip(records, outputs):
        plan, err = parse_plan(strip_trace(text))
        row = {"id": rec["id"], "decoded": plan is not None, "error": err}
        if plan is None:
            row.update(feasible=False, soft=None)
        else:
            v = verify_travel(plan, rec["profile"], rec["kb"])
            s = soft_score(plan, rec["prefs"], rec["kb"])
            feasible += int(v.feasible)
            parsed += 1
            if v.feasible:
                softs.append(s)
            for k in CONSTRAINTS:
                viol[k] += int(not v.hard[k])
            row.update(feasible=v.feasible, soft=s, hard=v.hard, cost=v.true_cost)
        rows.append(row)
    return {"n": n, "pr": feasible / n if n else 0.0, "dr": parsed / n if n else 0.0,
            "soft_mean": sum(softs) / len(softs) if softs else None, "violations": viol, "rows": rows}


def generate(cfg, model, tok, records: list[dict], max_new_tokens: int | None = None) -> list[str]:
    """greedy 解码（论文：T=0）。按设备配置选择 HF generate 或 vLLM；vLLM 不可用时退回 HF。"""
    import torch
    max_new = max_new_tokens or cfg.get("inference.decode.max_new_tokens")
    if cfg.get("inference.engine") == "vllm" and cfg.get("inference.vllm.enabled", default=False):
        try:
            return _generate_vllm(cfg, records, max_new)
        except ImportError:
            pass  # 未安装 vLLM（CUDA 13 镜像无兼容 wheel）→ 退回 HF generate（deviation B8）
    prompts = [prompt_ids(tok, r["system_prompt"], r["query"]) for r in records]
    tok.padding_side = "left"
    outs, bs = [], int(cfg.get("inference.decode.eval_batch", default=4))
    device = cfg.resolve_device()
    model.eval()
    for i in range(0, len(prompts), bs):
        enc = tok.pad({"input_ids": prompts[i:i + bs]}, padding=True, return_tensors="pt")
        enc = {k: v.to(device) for k, v in enc.items()}
        with torch.no_grad():
            out = model.generate(**enc, max_new_tokens=max_new, do_sample=False,
                                pad_token_id=tok.pad_token_id, eos_token_id=tok.eos_token_id)
        outs.extend(tok.batch_decode(out[:, enc["input_ids"].shape[1]:], skip_special_tokens=True))
    return outs


def _generate_vllm(cfg, records, max_new: int) -> list[str]:
    from transformers import AutoTokenizer
    from vllm import LLM, SamplingParams
    source = cfg.model_path("cmd_dpo.backbone")
    tok = AutoTokenizer.from_pretrained(source)
    prompts = [tok.apply_chat_template([{"role": "system", "content": r["system_prompt"]}, {"role": "user", "content": r["query"]}],
                                       tokenize=False, add_generation_prompt=True) for r in records]
    llm = LLM(model=source, gpu_memory_utilization=float(cfg.get("inference.vllm.gpu_memory_utilization")),
              max_model_len=int(cfg.get("inference.vllm.max_model_len")))
    sp = SamplingParams(temperature=0.0, max_tokens=max_new)
    return [o.outputs[0].text for o in llm.generate(prompts, sp)]


def evaluate(cfg, model, tok, records) -> dict:
    m = score_outputs(records, generate(cfg, model, tok, records))
    return m
