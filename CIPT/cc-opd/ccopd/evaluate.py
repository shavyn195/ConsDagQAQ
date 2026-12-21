"""CC-OPD 评测：held-out ifeval_like 行上 greedy 解码 + 官方 IFEval 指令检查器（instruction-level，strict）。
论文 App. A.6 用 T=0.6、n=3；本实现在设备配置中设置解码参数，默认 greedy（T=0），与其它方法口径一致。"""
from __future__ import annotations

import json

import torch

from .hir import read_jsonl
from .verifier import verify_response

HELDOUT = 32  # hir.jsonl 末尾 32 条 ifeval_like 行作为 held-out（训练时排除）


def heldout_rows(data_path: str) -> list[dict]:
    return [r for r in read_jsonl(data_path) if r["kind"] == "ifeval_like"][-HELDOUT:]


@torch.no_grad()
def evaluate_ifeval(cfg, model, tok, rows: list[dict]) -> dict:
    device = cfg.resolve_device()
    model.to(device).eval()
    max_new = int(cfg.get("inference.decode.max_new_tokens"))
    bs = int(cfg.get("inference.decode.eval_batch", default=4))
    tok.padding_side = "left"
    out, per_row = [], []
    for i in range(0, len(rows), bs):
        chunk = rows[i:i + bs]
        from cmdpo.data import CHAT_KWARGS
        prompts = [tok.apply_chat_template([{"role": "user", "content": r["prompt"]}], tokenize=True, add_generation_prompt=True,
                                           **CHAT_KWARGS) for r in chunk]
        enc = tok.pad({"input_ids": prompts}, padding=True, return_tensors="pt")
        enc = {k: v.to(device) for k, v in enc.items()}
        gen = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id,
                             eos_token_id=tok.eos_token_id)
        out.extend(tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True))
    n_prompt, n_pass, n_instr, n_instr_pass, unsupported = 0, 0, 0, 0, 0
    for r, text in zip(rows, out):
        from cmdpo.schema import split_trace
        from .verifier import check_response
        resp = split_trace(text)[1]  # 去掉 <think> 再验证（官方 eval 的 strip-thinking）
        res = check_response(resp, r["ground_truth"], r["kind"])
        if res is None:
            unsupported += 1
            continue
        n_prompt += 1
        n_pass += res["pass_all"]
        n_instr += res["n_instr"]
        n_instr_pass += res["n_pass"]
        per_row.append({"prompt": r["prompt"][:200], "response": text, "pass": res,
                        "truncated": len(tok(text)["input_ids"]) >= max_new})
    return {"n": n_prompt, "strict_prompt_pass": n_pass, "strict_prompt_rate": n_pass / max(1, n_prompt),
            "strict_instr_pass": n_instr_pass, "strict_instr_rate": n_instr_pass / max(1, n_instr),
            "unsupported": unsupported, "max_new_tokens": max_new, "rows": per_row}
