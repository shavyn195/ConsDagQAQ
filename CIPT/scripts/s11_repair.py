"""S11 training-only repair. Read S10c, never adapter outputs or held-out scores."""

from collections import Counter
from copy import deepcopy
import json
import re
from s10_repair import (
    OUT as PARENT,
    REPORT as PREVIOUS,
    verified,
    rev,
    check,
    verifier,
    amounts,
    retail_review,
    stable,
    violation,
    control_panel as summarize,
)
from s10_controls import PIN as MANIFEST, flights
from s11_routes import alternatives

GEN = "dual_qwen_s11_transit_1600"
OUT = PARENT.with_name("rtmed_s11_1600")
REPORT = PREVIOUS.with_name("s11")
PHRASES = (
    "A microphone built into a headset is fine.",
    "The microphone can be part of a headset.",
    "A headset with a built-in microphone would work for me.",
    "For the microphone, a headset mic is fine.",
)


def clarify(q):
    # Use request text alone. No product IDs, system verdict or model classifications.
    q = re.sub(
        r"\b(high.yield|recyclable) (?:printing )?suppl(y|ies)\b",
        lambda m: m[1] + (" cartridge" if m[2].lower() == "y" else " cartridges"),
        q,
        flags=re.I,
    )
    if re.search(r"\bmicrophone\b", q, re.I) and "headset" not in q.lower():
        check(
            not re.search(
                r"(?:standalone|stand-alone|separate|external|dedicated) mic", q, re.I
            ),
            "standalone mic",
        )
        q = q.rstrip() + " " + PHRASES[int(stable(q), 16) % len(PHRASES)]
    return q


def repair(p, t, tok):
    before = deepcopy(p)
    d = p["domain"]
    inst = rev.world(d, p["seed"])
    w, l = [rev.parse(p[s]["text"], d) for s in rev.SIDES]
    check(
        not rev.verify_pair(p, inst, (w, l))
        and t["query"] == p["query"]
        and t["target"] == w.render()
        and t["target_with_trace"] == rev.summary_trace(w, inst),
        p["id"],
    )
    gap = None
    method = "original"
    if d == "retail":
        q = clarify(p["query"])
        if q != p["query"]:
            method = "device_scope"
            for x in (p, t):
                x.update(
                    query=q, query_source="s11_device_scope", query_basis="request_only"
                )
        check(retail_review(p) == ([], None), p["id"])
    else:
        options = alternatives(p, inst, tok)
        gap = min(options, key=lambda n: (abs(n), options[n][0]))
        _, method, a, b = options[gap]
        check(
            flights(a) == flights(b) and len(a.items) == len(b.items),
            "flight/item mismatch",
        )
        check(
            a.total_stated_cost <= w.total_stated_cost
            and verifier.soft_score(a, p["prefs"], inst["kb"]) >= p["chosen"]["soft"],
            "positive regression",
        )
        w, l = a, b
        for side, obj in zip(rev.SIDES, (w, l), strict=True):
            v = verifier.verify_travel(obj, p["profile"], inst["kb"])
            p[side] = dict(
                text=obj.render(),
                soft=verifier.soft_score(obj, p["prefs"], inst["kb"]),
                verdict=v.to_json(),
            )
        p.update(
            delta_v=v.delta_v,
            delta_v_norm=verifier.verify_travel(
                l, p["profile"], inst["kb"], severity_mode="normalized"
            ).delta_v,
        )
        if method != "original":
            p["edit_kind"] = "s11_" + method + "_" + "_".join(violation(v))
    changed = [k for k in ("chosen", "rejected", "query") if p[k] != before[k]]
    if changed:
        p["repair_protocol"] = t["repair_protocol"] = "s11_transit_v1"
        t.update(target=w.render(), target_with_trace=rev.summary_trace(w, inst))
    check(not rev.verify_pair(p, inst, (w, l)) and not amounts(p)[0], p["id"])
    return dict(
        id=p["id"],
        domain=d,
        method=method,
        changed=changed,
        gap=gap,
        old_hard=before["rejected"]["verdict"]["hard"],
        new_hard=p["rejected"]["verdict"]["hard"],
        before=stable(json.dumps(before, sort_keys=True)),
        after=stable(json.dumps(p, sort_keys=True)),
    )


def build(model):
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(model, local_files_only=True)
    parent = json.loads(verified(PARENT / "manifest.json", MANIFEST))
    pairs, sft, held = (
        [
            json.loads(line)
            for line in verified(PARENT / n, parent["sha256"][n]).splitlines()
        ]
        for n in ("pairs.jsonl", "sft.jsonl", "eval.jsonl")
    )
    check(len(pairs) == len(sft) == 1600 and len(held) == 320, "wrong splits")
    changes = []
    for p, t in zip(pairs, sft, strict=True):
        check((p["seed"], p["domain"]) == (t["seed"], t["domain"]), "world")
        changes.append(repair(p, t, tok))
    q = {p["query"].casefold() for p in pairs}
    check(
        len(q) == 1600 and not q.intersection(p["query"].casefold() for p in held),
        "overlap or duplicate",
    )
    print(
        Counter(c["gap"] for c in changes),
        Counter(c["method"] for c in changes),
        flush=True,
    )
    return pairs, sft, held, changes


def control_panel(tok, pairs):
    panel = summarize(tok, pairs)
    s = panel["summary"]["travel"]
    check(s["equal_flights"] == s["n"] == 896, "unmatched flights")
    check(s["equal_tokens"] == 896, "unmatched travel lengths")
    check(
        all(
            any(
                p["domain"] == "travel"
                and p["profile"]["eta"] == n
                and not p["rejected"]["verdict"]["hard"]["pace"]
                for p in pairs
            )
            for n in (2, 3)
        ),
        "pace coverage lost",
    )
    return panel
