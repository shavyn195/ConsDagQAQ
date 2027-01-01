"""Audit world vs request overlap on the frozen 5090 split before interpreting scores."""

import collections
import hashlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "cmd-dpo"), str(ROOT / "cipt")]
from ciptlib.pairs import load_world

from ciptlib.compiler import compiler_examples
from ciptlib.train import intervention_window, supervised_window, planner_examples


def audit():
    raw = (ROOT / "data/processed/rtx5090_v1/cipt/pairs.jsonl").read_bytes()
    data = [json.loads(line) for line in raw.splitlines()]
    held, train = data[:300], data[300:]
    report = {"sha256": hashlib.sha256(raw).hexdigest()}
    assert (
        report["sha256"]
        == "57017ed148a2522858c2805a3ddeef25885c80f93b290fb146361b276bbce55b"
    )
    for name, get in [
        (
            "compiler",
            lambda rs: [(x["prompt"], x["target"]) for x in compiler_examples(rs)],
        ),
        ("planner_gold", lambda rs: planner_examples(rs, "gold")),
        (
            "request",
            lambda rs: [
                (r[f"request_{k}_{form}"], json.dumps(r[f"c_{k}"], sort_keys=True))
                for r in rs
                for k in "01"
                for form in ("explicit", "implicit")
            ],
        ),
    ]:
        a, b = get(train), get(held)
        table = collections.defaultdict(set)
        for x, y in a + b:
            table[x].add(y)
        seen = set(x for x, y in a)
        r = dict(
            train=len(a),
            held=len(b),
            unique_train=len(seen),
            unique_held=len(set(x for x, y in b)),
            seen_held=sum(x in seen for x, y in b),
            inputs_with_multiple_targets=sum(len(v) > 1 for v in table.values()),
        )

        if name != "request":
            assert r["seen_held"] == r["inputs_with_multiple_targets"] == 0
        report[name] = r
    for seed in range(3):
        counts = collections.Counter(
            i for step in range(1125) for i in supervised_window(6000, step, 16, seed)
        )
        assert len(counts) == 6000 and set(counts.values()) == {3}
        counts = collections.Counter(
            i for step in range(75) for i in intervention_window(train, step, 16, seed)
        )
        assert len(counts) == 1200 and set(counts.values()) == {1}
        report[f"seed{seed}"] = dict(
            compiler_expected_examples=6000,
            compiler_expected_passes=3,
            preference_if_full_retention=len(counts),
        )

    stats = collections.Counter()
    for r in data:
        w = load_world(r)
        for k in "01":
            clauses = (
                r[f"request_{k}_implicit"]
                .removeprefix("Please set up the reporting workflow. ")
                .removesuffix(".")
                .split("; ")
            )
            assert len(clauses) == len(r["c_" + k])
            for phrase, c in zip(clauses, r["c_" + k]):
                t = c["type"]
                if t in ("budget", "deadline", "data_policy"):
                    key = "restricted_" + t if "restricted" in phrase else t
                    assert w["policy_options" if key != t else "policy"][key] == c.get(
                        "level", c.get("value")
                    )
                    stats[key] += 1
                else:
                    if t == "ordering":
                        assert ("audit" == c["first"]) == phrase.startswith(
                            "run the optional"
                        )
                        tool = c["second"] if c["first"] == "audit" else c["first"]
                        assert w["tools"][tool].stage == "analyze"
                    else:
                        tool = c["tool"]
                        assert (t == "forbid") == phrase.startswith(
                            ("do not", "stay away")
                        )
                        if tool == "audit":
                            assert "optional extra verification" in phrase
                            stats["audit"] += 1
                            continue
                        assert w["tools"][tool].stage + " stage" in phrase
                    x = w["tools"][tool]
                    y = next(
                        v
                        for v in w["tools"].values()
                        if v.stage == x.stage and v.name != x.name
                    )
                    assert (
                        "cheaper, slower" in phrase
                        and x.cost < y.cost
                        and x.duration > y.duration
                    ) or (
                        "pricier, faster" in phrase
                        and x.cost > y.cost
                        and x.duration < y.duration
                    )
                    stats[t] += 1
    report["implicit_clauses"] = dict(stats)
    report["wording"] = {}
    for form in ["implicit", "explicit"]:
        a, b = [
            set(x[f"request_{k}_{form}"] for x in t for k in "01")
            for t in (data[:300], data[300:])
        ]
        report["wording"][form] = dict(
            train_strings=len(b),
            held_strings=len(a),
            seen_held_rows=sum(x[f"request_{k}_{form}"] in b for x in held for k in "01"),
        )
    return report


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with Python assertions enabled")
    print(json.dumps(audit(), indent=2))
