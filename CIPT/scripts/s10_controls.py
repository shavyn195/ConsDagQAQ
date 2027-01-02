"""S10 sensitivity panel. Keep the full release and its original violations separate."""

import argparse
from collections import Counter
from pathlib import Path
from dataclasses import replace
import json

from s10_repair import (
    OUT,
    REPORT,
    verified,
    stable,
    rev,
    retail,
    verifier,
    check,
    violation,
    timed,
    amounts,
)
from dual_readout import digest
from audit_data import edit_profile
from release_s8 import save

PIN = "30bbbc9118215f863f25b9eb572e3ac791c40a63c53c981a1754337f579d434b"


def lengths(tok, texts):
    return [len(v) for v in tok(texts, add_special_tokens=False)["input_ids"]]


def flights(obj):
    return sum(getattr(x, "type", None) == "flight" for x in obj.items)


def one_edit(w, inst, travel):
    kb = inst["kb"]
    if not travel:
        keys = [i.db_lookup_key for i in w.items]
        for i, key in enumerate(keys):
            for k, val in kb["products"].items():
                if k not in keys and val["category"] == kb["products"][key]["category"]:
                    yield retail.plan_for(keys[:i] + [k] + keys[i + 1 :], kb)
        return
    for i, it in enumerate(w.items):
        if it.type != "flight":
            table = kb[rev.synthesis.TYPE_TABLE[it.type]]
            for k, val in table.items():
                if val["city"] == table[it.db_lookup_key]["city"] and not any(
                    x.db_lookup_key == k for x in w.items
                ):
                    other = replace(
                        it, db_lookup_key=k, stated_price=float(val["price"])
                    )
                    yield rev.fixed_fields(
                        replace(w, items=w.items[:i] + [other] + w.items[i + 1 :]),
                        kb,
                        True,
                    )
        if not it.start_time:
            continue
        duration = verifier._minutes(it.end_time) - verifier._minutes(it.start_time)
        # Only shrink an existing gap to create a near miss. Preserve the event's duration.
        for j in (i - 1, i + 1):
            if not 0 <= j < len(w.items):
                continue
            neighbor = w.items[j]
            if neighbor.day != it.day or not neighbor.start_time:
                continue
            city = verifier.item_location(it, kb)
            dest = verifier.item_location(neighbor, kb)
            gap = kb["travel_time"][city + "|" + dest]
            for miss in (15, 30, 45):
                start = (
                    verifier._minutes(neighbor.end_time) + gap - miss
                    if j < i
                    else verifier._minutes(neighbor.start_time) - gap + miss - duration
                )
                if not 360 <= start < 1440 - duration:
                    continue
                tmp = replace(
                    w, items=w.items[:i] + [timed(it, start)] + w.items[i + 1 :]
                )
                times = [
                    x.start_time for x in tmp.items if x.start_time and x.day == it.day
                ]
                if times == sorted(times):
                    yield tmp


def control(row, tok):
    d = row["domain"]
    travel = d == "travel"
    w, l = [rev.parse(row[k]["text"], d) for k in rev.SIDES]
    n, m = lengths(tok, [w.render(), l.render()])
    if n == m and flights(w) == flights(l) and len(w.items) == len(l.items):
        return row, "original"
    inst = rev.world(d, row["seed"])
    kb = inst["kb"]
    verify = verifier.verify_travel if travel else retail.verify_retail
    soft = verifier.soft_score if travel else retail.soft_score
    options = {}
    for obj in one_edit(w, inst, travel):
        v = verify(obj, row["profile"], kb)
        if v.feasible or len(violation(v)) != 1:
            continue
        if travel and rev.itinerary(obj, inst, allow_time_violation=not v.hard["time"]):
            continue
        options[obj.render()] = (obj, v)
    if not options:
        return None, "unmatched"
    choices = []
    for text, length in zip(options, lengths(tok, list(options)), strict=True):
        if length != n:
            continue
        obj, v = options[text]
        # Prefer the old failure class. Use no soft scores or model outputs to break ties.
        old = row["rejected"]["verdict"]["hard"]
        rank = (
            v.hard != old,
            not any(not v.hard[k] and not old[k] for k in v.hard),
            edit_profile(obj, l)["items"],
            stable(row["id"] + text),
        )
        choices.append((rank, text))
    if not choices:
        return None, "unmatched"
    text = min(choices)[1]
    obj, v = options[text]
    check(edit_profile(w, obj)["items"] == 1, "not a single edit")
    out = dict(
        row,
        repair_protocol="s10_control_v1",
        edit_kind="control_" + violation(v)[0],
        rejected=dict(text=text, soft=soft(obj, row["prefs"], kb), verdict=v.to_json()),
        delta_v=v.delta_v,
        delta_v_norm=verify(
            obj, row["profile"], kb, severity_mode="normalized"
        ).delta_v,
    )
    check(not amounts(out)[0] and not rev.verify_pair(out, inst, (w, obj)), row["id"])
    return out, "single_edit"


def panel(tok):
    meta = json.loads(verified(OUT / "manifest.json", PIN))
    rows = [
        json.loads(l)
        for l in verified(
            OUT / "pairs.jsonl", meta["sha256"]["pairs.jsonl"]
        ).splitlines()
    ]
    selected = []
    counts = Counter()
    missing = []
    for p in rows:
        obj, mode = control(p, tok)
        d = p["domain"]
        counts[d + "/" + mode] += 1
        if obj is None:
            missing.append(p["id"])
            continue
        w, l = [rev.parse(obj[k]["text"], d) for k in rev.SIDES]
        a, b = lengths(tok, [w.render(), l.render()])
        check(
            (len(w.items), flights(w), a) == (len(l.items), flights(l), b), "shortcut"
        )
        counts[d + "/soft"] += int(obj["chosen"]["soft"] > obj["rejected"]["soft"])
        label = "+".join(
            sorted(k for k, b in obj["rejected"]["verdict"]["hard"].items() if not b)
        )
        counts[d + "/violation/" + label] += 1
        selected.append(obj)
    return selected, dict(
        parent=PIN,
        diagnostic_only=True,
        missing=missing,
        counts=counts,
        total=len(selected),
    )


if __name__ == "__main__":
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(
        "models/Qwen3-4B-Instruct-2507", local_files_only=True
    )
    rows, summary = panel(tok)
    path = REPORT / "controls.jsonl"
    payload = b"".join(
        (json.dumps(p, sort_keys=True, ensure_ascii=False) + "\n").encode()
        for p in rows
    )
    if path.exists():
        check(payload == path.read_bytes(), "different panel")
    else:
        with path.open("xb") as f:
            f.write(payload)
    summary["sha256"] = digest(path)
    save(REPORT / "controls.json", summary)
    print(
        summary["sha256"], summary["total"], summary["counts"], summary["missing"][:10]
    )
