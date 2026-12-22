"""Bounded typed edits relative to a fixed G0 (proposal §2.2–2.4).

Current experiment uses at most one stage replacement or optional audit insertion.
Node IDs belong to G0 and remain stable when tools are replaced.
"""
from __future__ import annotations

import json


def baseline_nodes(baseline: list[str]) -> list[dict]:
    return [{"id": f"n{i}", "tool": tool} for i, tool in enumerate(baseline)]


def apply_edits(world: dict, baseline: list[str], script: list, max_edits: int = 1) -> list[str]:
    """Validate edits before applying; invalid/unsupported scripts raise ValueError.

    Functional preconditions and request constraints are checked separately by feasible().
    """
    if not isinstance(script, list) or len(script) > max_edits:
        raise ValueError("edit budget exceeded or script is not a list")
    nodes = baseline_nodes(baseline)
    for edit in script:
        if not isinstance(edit, dict):
            raise ValueError("edit must be an object")
        op = edit.get("op")
        fields = {"replace": {"op", "node", "tool"}, "insert": {"op", "node", "tool", "before"}}
        if not isinstance(op, str) or op not in fields or set(edit) != fields[op]:
            raise ValueError("unsupported edit or fields")
        if not all(isinstance(v, str) for v in edit.values()):
            raise ValueError("edit values must be strings")
        tool = world["tools"].get(edit["tool"])
        if tool is None:
            raise ValueError("unknown tool")
        ids = [n["id"] for n in nodes]
        if op == "replace":
            if edit["node"] not in ids:
                raise ValueError("unknown node")
            node = nodes[ids.index(edit["node"])]
            old = world["tools"][node["tool"]]
            if old.stage != tool.stage or node["tool"] == edit["tool"]:
                raise ValueError("replacement must change tool within the same stage")
            node["tool"] = edit["tool"]
        else:
            if edit["node"] != "audit" or edit["node"] in ids or tool.stage != "audit" or edit["before"] not in ids:
                raise ValueError("only a fresh optional audit node can be inserted")
            nodes.insert(ids.index(edit["before"]), {"id": "audit", "tool": edit["tool"]})
    return [n["tool"] for n in nodes]


def canonical_script(world: dict, baseline: list[str], target: list[str]) -> list[dict]:
    if baseline == target:
        return []
    if len(baseline) == len(target):
        changes = [i for i, (a, b) in enumerate(zip(baseline, target)) if a != b]
        if len(changes) != 1:
            raise ValueError("target exceeds one replacement")
        i = changes[0]
        script = [{"op": "replace", "node": f"n{i}", "tool": target[i]}]
    elif len(target) == len(baseline) + 1 and target.count("audit") == 1:
        i = target.index("audit")
        if target[:i] + target[i + 1:] != baseline or i >= len(baseline):
            raise ValueError("unsupported insertion")
        script = [{"op": "insert", "node": "audit", "tool": "audit", "before": f"n{i}"}]
    else:
        raise ValueError("target is outside the bounded edit space")
    if apply_edits(world, baseline, script) != target:
        raise ValueError("edit does not reconstruct target")
    return script


def script_text(rec: dict, target: str) -> str:
    from .pairs import load_world
    return json.dumps(canonical_script(load_world(rec), rec["baseline"], rec[target]), sort_keys=True)


def parse_script(text: str) -> list:
    from cmdpo.schema import split_trace
    body = split_trace(text)[1].strip()
    if body.startswith("```json") and body.endswith("```"):
        body = body[7:-3].strip()
    elif body.startswith("```") and body.endswith("```"):
        body = body[3:-3].strip()
    try:
        obj = json.loads(body)
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid script JSON") from exc
    if not isinstance(obj, list):
        raise ValueError("script must be a list")
    return obj
