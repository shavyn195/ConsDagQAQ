"""Schema-required 输出解析（论文 App.12.1, p.12）。

所有模型必须输出 <plan>{...JSON...}</plan>，且内容严格满足 schema；
解析失败即记为 decode failure，**任何阶段都不做 LLM 辅助重解析**。
"""
from __future__ import annotations

import json
import re
import math
from dataclasses import dataclass, asdict

ITEM_TYPES = ("flight", "hotel", "restaurant", "activity")
ITEM_REQUIRED = {"name": str, "type": str, "day": int, "stated_price": (int, float), "db_lookup_key": str}
ITEM_OPTIONAL = {"start_time": str, "end_time": str}
_PLAN_RE = re.compile(r"<plan>\s*(\{.*\})\s*</plan>", re.DOTALL)
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


@dataclass
class PlanItem:
    name: str
    type: str
    day: int
    db_lookup_key: str
    stated_price: float
    start_time: str | None = None
    end_time: str | None = None


@dataclass
class Plan:
    items: list[PlanItem]
    total_stated_cost: float
    destinations_visited: list[str]

    def to_json(self) -> str:
        d = asdict(self)
        for it in d["items"]:
            for k in ("start_time", "end_time"):
                if it[k] is None:
                    it.pop(k)
        return json.dumps(d, ensure_ascii=False, separators=(",", ":"))

    def render(self) -> str:
        """canonical 序列化：<plan>{json}</plan>，键顺序固定。"""
        return "<plan>" + self.to_json() + "</plan>"


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0


def validate_plan_json(obj) -> tuple[Plan | None, str | None]:
    """严格校验 schema；返回 (Plan, None) 或 (None, 失败原因)。"""
    if not isinstance(obj, dict):
        return None, "plan 不是 JSON 对象"
    if set(obj) - {"items", "total_stated_cost", "destinations_visited"}:
        return None, f"plan 含未知键 {sorted(set(obj) - {'items', 'total_stated_cost', 'destinations_visited'})}"
    if not isinstance(obj.get("items"), list) or not obj["items"]:
        return None, "items 必须为非空列表"
    if not _is_num(obj.get("total_stated_cost")):
        return None, "total_stated_cost 必须为数字"
    dv = obj.get("destinations_visited")
    if not isinstance(dv, list) or not all(isinstance(x, str) for x in dv):
        return None, "destinations_visited 必须为字符串列表"
    items = []
    for i, raw in enumerate(obj["items"]):
        if not isinstance(raw, dict):
            return None, f"items[{i}] 不是对象"
        keys = set(raw)
        if keys - set(ITEM_REQUIRED) - set(ITEM_OPTIONAL):
            return None, f"items[{i}] 含未知键 {sorted(keys - set(ITEM_REQUIRED) - set(ITEM_OPTIONAL))}"
        for k, ty in ITEM_REQUIRED.items():
            if k not in raw or not isinstance(raw[k], ty) or isinstance(raw[k], bool):
                return None, f"items[{i}].{k} 缺失或类型错误"
        if not _is_num(raw["stated_price"]):
            return None, "invalid stated_price"
        if raw["type"] not in ITEM_TYPES:
            return None, f"items[{i}].type={raw['type']!r} 不在 {ITEM_TYPES}"
        if raw["day"] < 1:
            return None, f"items[{i}].day 必须 ≥ 1"
        for k in ITEM_OPTIONAL:
            if k in raw:
                if not isinstance(raw[k], str) or not _TIME_RE.match(raw[k]):
                    return None, f"items[{i}].{k} 必须为 HH:MM"
        items.append(PlanItem(raw["name"], raw["type"], raw["day"], raw["db_lookup_key"], float(raw["stated_price"]),
                               raw.get("start_time"), raw.get("end_time")))
    return Plan(items, float(obj["total_stated_cost"]), list(dv)), None


def parse_plan(text: str) -> tuple[Plan | None, str | None]:
    """从模型输出中提取并校验 plan；不做任何 LLM 重解析。"""
    if text.count("<plan>") > 1 or text.count("</plan>") > 1:
        return None, "multiple plan blocks"
    m = _PLAN_RE.search(text)
    if not m:
        if "<plan>" in text:
            return None, "<plan> 未闭合（输出被截断或未输出 </plan>）"
        return None, "未找到 <plan>...</plan> 块"
    try:
        obj = json.loads(m.group(1))
    except json.JSONDecodeError as e:
        return None, f"JSON 解析失败：{e}"
    return validate_plan_json(obj)


def split_trace(text: str) -> tuple[str | None, str]:
    """拆出 <think>...</think> 轨迹与其后的正文（Stage 2 去除 reasoning trace 用）。"""
    m = re.search(r"<think>(.*?)</think>", text, re.DOTALL)
    if not m:
        return None, text
    return m.group(1).strip(), (text[:m.start()] + text[m.end():]).strip()


def strip_trace(text: str) -> str:
    return split_trace(text)[1]
