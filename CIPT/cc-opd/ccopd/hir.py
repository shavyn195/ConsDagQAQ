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
    """inline_remove：从完整指令中精确删除第 excluded_index 条约束的文本片段。
    重复文本约束按列表顺序定位第 index 次出现（优先在 Constraints 块内匹配），避免总删到第一次。"""
    if not 0 <= excluded_index < len(criteria):
        raise IndexError(f"excluded_index {excluded_index} out of range")
    target = criteria[excluded_index]
    # render_instruction strips trailing whitespace from the final criterion.
    # HIR 6089 and 6090 include a newline there, so literal removal would fail.
    if excluded_index == len(criteria) - 1:
        target = target.rstrip()
    if not target.strip():
        raise ValueError("Empty criterion")
    idx = -1
    marker = "\n\nConstraints:\n"
    start = full_instruction.rfind(marker)
    if start != -1:
        occ = sum(1 for c in criteria[:excluded_index] if c == target)
        pos = start + len(marker)
        needle = "- " + target
        for _ in range(occ + 1):
            found = full_instruction.find(needle, pos)
            while found != -1 and found + len(needle) < len(full_instruction) and full_instruction[found + len(needle)] not in "\n":
                found = full_instruction.find(needle, found + 1)
            if found == -1:
                break
            idx = found + 2
            pos = found + len(needle)
    if idx == -1:  # 非 render_instruction 构造的文本：退回首次匹配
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


# ---------------------------------------------------------------------------
# train/eval 切分（单一事实来源）。此前训练侧按位置 rows[:-32] 截断、评测侧按 kind 过滤取末 32 条，
# 两套口径不一致：hir.jsonl 末 32 行全是 llm_checker，评测的 32 条 ifeval_like 全在训练前缀内（全量泄漏）。
# 现在 prepare 阶段物化 train.jsonl / eval.jsonl / eval_ids.json，三处消费方一律读固化切分。
# ---------------------------------------------------------------------------
HELDOUT = 32  # 末尾 32 条 ifeval_like 行作为 held-out 评测集（训练侧排除）


def split_rows(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """eval = 末 HELDOUT 条 ifeval_like；train = 其余全部行（按 id 排除，id 在 HIR-16K 内唯一）。"""
    eval_part = [r for r in rows if r["kind"] == "ifeval_like"][-HELDOUT:]
    eval_ids = {r["id"] for r in eval_part}
    train_part = [r for r in rows if r["id"] not in eval_ids]
    return train_part, eval_part


def write_split(rows: list[dict], out_dir, *, full_hir=False) -> dict:
    """物化切分（与 CM-DPO 线的 sft/pairs/eval 文件模式对齐）；返回切分统计。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    train_part, eval_part = (rows, []) if full_hir else split_rows(rows)
    for name, part in (("train.jsonl", train_part), ("eval.jsonl", eval_part)):
        with open(out_dir / name, "w", encoding="utf-8", newline="\n") as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    ids = [r["id"] for r in eval_part]
    (out_dir / "eval_ids.json").write_text(json.dumps(ids, ensure_ascii=False), encoding="utf-8")
    return {"train": len(train_part), "eval": len(eval_part)}


def train_rows(data_path) -> list[dict]:
    """训练行（ppo / grpo 消费）：优先读 prepare 物化的 train.jsonl；缺失时按切分规则从 hir.jsonl 回退过滤。"""
    materialized = Path(data_path).parent / "train.jsonl"
    if materialized.exists():
        return read_jsonl(materialized)
    return split_rows(read_jsonl(data_path))[0]


def eval_rows(data_path) -> list[dict]:
    """评测行（evaluate 消费）：优先读 eval.jsonl；缺失时按 eval_ids.json 过滤（再缺失按末 HELDOUT 条 ifeval_like）。"""
    d = Path(data_path).parent
    if (d / "eval.jsonl").exists():
        return read_jsonl(d / "eval.jsonl")
    rows = read_jsonl(data_path)
    ids_file = d / "eval_ids.json"
    if ids_file.exists():
        eval_ids = set(json.loads(ids_file.read_text(encoding="utf-8")))
        return [r for r in rows if r["id"] in eval_ids]
    return split_rows(rows)[1]
