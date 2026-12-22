"""数据装配：把合成记录转成张量（prompt / response 掩码），与具体设备无关。"""
from __future__ import annotations

import json
from pathlib import Path

import torch


def read_jsonl(path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def write_jsonl(path, records) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


CHAT_KWARGS: dict = {}  # apply_chat_template 的额外参数（如 Qwen3 的 enable_thinking），由设备配置 inference.chat_template_kwargs 注入


def set_chat_kwargs(cfg) -> dict:
    """训练与评测必须使用同一 chat template 参数，统一在这里设置。"""
    global CHAT_KWARGS
    CHAT_KWARGS = dict(cfg.get("inference.chat_template_kwargs", default={}) or {})
    return CHAT_KWARGS


def prompt_ids(tok, system_prompt: str, query: str) -> list[int]:
    """system + user 两条消息，按模型自身 chat template 加 generation prompt。"""
    return tok.apply_chat_template([{"role": "system", "content": system_prompt}, {"role": "user", "content": query}],
                                   tokenize=True, add_generation_prompt=True, **CHAT_KWARGS)


def encode_example(tok, system_prompt: str, query: str, target: str, max_len: int) -> dict | None:
    """返回 input_ids / labels / response_mask；prompt 超长返回 None（由调用方统计丢弃）。"""
    p = prompt_ids(tok, system_prompt, query)
    r = tok(target, add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
    ids = p + r
    if len(ids) > max_len:
        return None
    labels = [-100] * len(p) + r
    mask = [0] * len(p) + [1] * len(r)
    return {"input_ids": ids, "labels": labels, "response_mask": mask}


def collate(batch: list[dict], pad_id: int) -> dict:
    n = max(len(b["input_ids"]) for b in batch)
    out = {"input_ids": [], "labels": [], "response_mask": [], "attention_mask": []}
    for b in batch:
        k = n - len(b["input_ids"])
        out["input_ids"].append(b["input_ids"] + [pad_id] * k)
        out["labels"].append(b["labels"] + [-100] * k)
        out["response_mask"].append(b["response_mask"] + [0] * k)
        out["attention_mask"].append([1] * len(b["input_ids"]) + [0] * k)
    return {k: torch.tensor(v, dtype=torch.long) for k, v in out.items()}


def collate_pairs(pairs: list[dict], tok, max_len: int, delta_field: str = "delta_v") -> tuple[dict, dict, dict, int]:
    """DPO 批次：返回 (chosen_batch, rejected_batch, 元数据张量, 因超长丢弃的条数)。
    delta_field 支持 "delta_v"（正文原始尺度）或 "delta_v_norm"（附录 12.3 归一化尺度）。"""
    chosen, rejected, meta = [], [], []
    dropped = 0
    for p in pairs:
        c = encode_example(tok, p["system_prompt"], p["query"], p["chosen"]["text"], max_len)
        r = encode_example(tok, p["system_prompt"], p["query"], p["rejected"]["text"], max_len)
        if c is None or r is None:
            dropped += 1
            continue
        chosen.append(c)
        rejected.append(r)
        meta.append(p)
    if not chosen:
        raise RuntimeError(f"该 micro-batch 全部 {len(pairs)} 条样本超过 max_len={max_len}（prompt 过长）")
    pad = tok.pad_token_id
    stats = {"delta_v": torch.tensor([float(p.get(delta_field, p["delta_v"])) for p in meta]), "soft_c": torch.tensor([float(p["chosen"]["soft"]) for p in meta]),
             "soft_r": torch.tensor([float(p["rejected"]["soft"]) for p in meta]), "hard_ok": torch.tensor([float(p["hard_ok"]) for p in meta])}
    return collate(chosen, pad), collate(rejected, pad), stats, dropped
