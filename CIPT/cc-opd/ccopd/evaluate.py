"""CC-OPD 评测：held-out ifeval_like 行上 greedy 解码 + 官方 IFEval 指令检查器（instruction-level，strict）。
论文 App. A.6 用 T=0.6、n=3；本实现在设备配置中设置解码参数，默认 greedy（T=0），与其它方法口径一致。"""
from __future__ import annotations

import json

import torch

from .hir import eval_rows
from .verifier import verify_response


def heldout_rows(data_path: str) -> list[dict]:
    """评测行：读 prepare 物化的 eval.jsonl；文件缺失时按 eval_ids.json / 切分规则回退（见 hir.eval_rows）。"""
    return eval_rows(data_path)


@torch.no_grad()
def evaluate_ifeval(cfg, model, tok, rows: list[dict], max_tokens=None) -> dict:
    device = cfg.resolve_device()
    model.to(device).eval()
    max_new = max_tokens or int(cfg.get("inference.decode.max_new_tokens"))
    bs = int(cfg.get("inference.decode.eval_batch", default=4))
    tok.padding_side = "left"
    out, truncated, per_row = [], [], []
    for i in range(0, len(rows), bs):
        chunk = rows[i:i + bs]
        from cmdpo.data import CHAT_KWARGS
        prompts = [tok.apply_chat_template([{"role": "user", "content": r["prompt"]}], tokenize=True, add_generation_prompt=True,
                                           **CHAT_KWARGS) for r in chunk]
        enc = tok.pad({"input_ids": prompts}, padding=True, return_tensors="pt")
        enc = {k: v.to(device) for k, v in enc.items()}
        gen = model.generate(**enc, max_new_tokens=max_new, do_sample=False, pad_token_id=tok.pad_token_id,
                             eos_token_id=tok.eos_token_id)
        gen_ids = gen[:, enc["input_ids"].shape[1]:].tolist()
        out.extend(tok.batch_decode(gen_ids, skip_special_tokens=True))
        # 按实际生成 token 判定截断：达到预算且未出现 EOS；不能用重新分词后的长度（与生成 token 数不等价）
        truncated.extend(tok.eos_token_id not in ids for ids in gen_ids)
    n_prompt, n_pass, n_instr, n_instr_pass, unsupported = 0, 0, 0, 0, 0
    for r, text, trunc in zip(rows, out, truncated):
        from .verifier import check_response
        resp = text.rsplit("</think>", 1)[-1].strip()  # 与官方 strip-thinking 一致，含多个 closing tag 时取最后一个
        res = check_response(resp, r["ground_truth"], r["kind"], prompt=r["prompt"])
        if res is None:
            unsupported += 1
            continue
        n_prompt += 1
        n_pass += res["pass_all"]
        n_instr += res["n_instr"]
        n_instr_pass += res["n_pass"]
        per_row.append({"prompt": r["prompt"][:200], "response": text, "pass": res, "truncated": trunc})
    return {"n": n_prompt, "strict_prompt_pass": n_pass, "strict_prompt_rate": n_pass / max(1, n_prompt),
            "strict_instr_pass": n_instr_pass, "strict_instr_rate": n_instr_pass / max(1, n_instr),
            "unsupported": unsupported, "max_new_tokens": max_new, "rows": per_row}
