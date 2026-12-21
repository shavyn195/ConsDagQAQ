"""HIR-16K 语料处理 + 指令渲染 + 留一法 prompt 构造。

render_instruction / build_cf_instruction 与官方代码逐行一致：
  code/verl/trainer/ppo/cc_opd.py::build_cf_instruction
  training/scripts/prepare_hir16k.py::render_instruction
"""
from __future__ import annotations

import json
import re
from pathlib import Path


def read_jsonl(path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def classify_ground_truth(gt) -> str:
    if not isinstance(gt, dict):
        return "unknown"
    keys = set(gt)
    if {"instruction_id_list", "kwargs"}.issubset(keys):
        return "ifeval_like"
    if {"constraints", "constraint_pattern"}.issubset(keys):
        return "constraint_table"
    if {"checker", "functions"}.issubset(keys):
        return "llm_checker"
    return "unknown"


def render_instruction(prompt_text: str, criteria: list[str]) -> str:
    block = "\n".join(f"- {c}" for c in criteria) if criteria else "- Follow the user request faithfully."
    return f"{prompt_text.strip()}\n\nConstraints:\n{block}".strip()


_INLINE_REMOVE_DOUBLE_SPACE = re.compile(r" {2,}")
_INLINE_REMOVE_LEADING_SPACES_BEFORE_NL = re.compile(r" +\n")
_INLINE_REMOVE_TRAILING_SPACES_AFTER_NL = re.compile(r"\n +")
_INLINE_REMOVE_TRIPLE_NL = re.compile(r"\n{3,}")


def _normalize_inline_seam(text: str) -> str:
    text = _INLINE_REMOVE_DOUBLE_SPACE.sub(" ", text)
    text = _INLINE_REMOVE_LEADING_SPACES_BEFORE_NL.sub("\n", text)
    text = _INLINE_REMOVE_TRAILING_SPACES_AFTER_NL.sub("\n", text)
    text = _INLINE_REMOVE_TRIPLE_NL.sub("\n\n", text)
    return text.strip()


def build_cf_instruction(full_instruction: str, criteria: list[str], excluded_index: int) -> str:
    """inline_remove：从完整指令中精确删除第 excluded_index 条约束的文本片段。"""
    if not 0 <= excluded_index < len(criteria):
        raise IndexError(f"excluded_index {excluded_index} out of range")
    target = criteria[excluded_index]
    idx = full_instruction.find(target)
    if idx == -1:
        raise ValueError("inline_remove cannot locate rubric substring in full_instruction")
    seam = full_instruction[:idx] + full_instruction[idx + len(target):]
    return _normalize_inline_seam(seam)


def load_hir(path, *, kinds=None, limit=None) -> list[dict]:
    """每条样本：{id, prompt(完整指令), criteria, kind, ground_truth}。"""
    rows = []
    for i, r in enumerate(read_jsonl(path)):
        kind = classify_ground_truth(r.get("ground_truth"))
        if kinds and kind not in kinds:
            continue
        rows.append({"id": str(r.get("id", i)), "prompt": render_instruction(r["prompt"], r["criteria"]),
                     "criteria": list(r["criteria"]), "kind": kind, "ground_truth": r.get("ground_truth", {})})
        if limit and len(rows) >= limit:
            break
    return rows


def hir_stats(rows: list[dict]) -> dict:
    from collections import Counter
    n = [len(r["criteria"]) for r in rows]
    return {"n": len(rows), "kinds": dict(Counter(r["kind"] for r in rows)),
            "constraints_mean": sum(n) / len(n) if n else 0, "constraints_min": min(n) if n else 0, "constraints_max": max(n) if n else 0}
