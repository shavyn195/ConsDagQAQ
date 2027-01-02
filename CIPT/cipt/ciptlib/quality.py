"""Independent input checks for the bounded-edit CIPT experiment."""

from collections import Counter
import hashlib
import json

from . import pairs
from .compiler import compiler_examples, decode_annotation
from .train import COMPILER_SYSTEM, PLANNER_SYSTEM, encode, pair_specs, planner_examples
from .world import STAGES

VIEWS = ("0_explicit", "1_explicit", "0_implicit", "1_implicit", "N")


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def signature(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def check_source(rows, start, n):
    """Replay the ordered sample, including rejection sampling; never select on model scores."""
    require(len(rows) == n and n > 0, "Wrong CIPT dataset size")
    frozen = bool(rows[0].get("proposal_source"))
    require(
        all(bool(r.get("proposal_source")) == frozen for r in rows),
        "Mixed proposal sources",
    )
    if not frozen:
        expected = pairs.synthesize(n, seed=start)["pairs"]
    else:
        expected = []
        last = start - 1
        for i, r in enumerate(rows):
            require(
                r["proposal_source"] == "frozen_typed_proposal_v1" and r["seed"] > last,
                "Invalid proposal order",
            )
            last = r["seed"]
            replay = pairs.build_pair(
                last, pairs.INTERVENTIONS[i % 6], proposal=r["baseline"]
            )
            expected.append(dict(replay, proposal_source=r["proposal_source"]))
    seen = set()
    split = max(1, n // 5)
    counts = {}
    for name, part in (("held", rows[:split]), ("train", rows[split:])):
        kinds = Counter(r["kind"] for r in part)
        require(
            set(kinds) == set(pairs.INTERVENTIONS) and len(set(kinds.values())) == 1,
            f"Unbalanced {name} intervention types",
        )
        counts[name] = dict(kinds)
    for r, original in zip(rows, expected, strict=True):
        require(
            signature(r) == signature(original), f"Source replay mismatch: {r['id']}"
        )
        world = pairs.load_world(r)
        # The generator adds policy choices after sampling the tools. Different
        # interventions on one tool catalogue still count as the same base world.
        key = signature([r["world"]["tools"], r["world"]["goal"]])
        require(key not in seen, "Repeated tool catalogue")
        seen.add(key)
        for stage in STAGES:
            a, b = (world["tools"][stage + "_" + k] for k in ("a", "b"))
            require(
                a.cost < b.cost and a.duration > b.duration,
                "Incorrect implicit tool descriptor",
            )
        for view, x in zip(VIEWS, compiler_examples([r]), strict=True):
            actual, valid, evidence = decode_annotation(
                x["target"], r["request_" + view], world
            )
            target = [] if view == "N" else r["c_" + view[0]]
            require(
                valid and actual == target and len(evidence) == len(target),
                f"Compiler target mismatch: {r['id']}",
            )
    return dict(
        distinct_catalogues=len(seen),
        by_split=counts,
        compiler_targets=len(rows) * 5,
        source="stored_proposals" if frozen else "seed_replay",
    )


def verify_annotations(rows, preds):
    """Retain genuine errors in the denominator. Reject inconsistent cached parses."""
    require(
        len(rows) == len(preds) and set(preds) == {r["id"] for r in rows},
        "Wrong prediction IDs",
    )
    invalid = Counter()
    for r in rows:
        world = pairs.load_world(r)
        p = preds[r["id"]]
        for view in VIEWS:
            key = "c_" + ("N_unconstrained" if view == "N" else view)
            raw = p.get(key + "_raw")
            require(
                isinstance(raw, str) and type(p.get(key + "_valid")) is bool,
                "Missing raw prediction or validity",
            )
            parsed, valid, spans = decode_annotation(raw, r["request_" + view], world)
            require(
                valid == p[key + "_valid"]
                and signature([parsed, spans])
                == signature([p.get(key), p.get(key + "_evidence")]),
                f"Raw prediction mismatch: {r['id']}/{view}",
            )
            if not valid:
                invalid[view] += 1
    return dict(
        records=len(rows),
        outputs=len(rows) * len(VIEWS),
        invalid=dict(invalid),
        sha256=signature(preds),
    )


def sequence(tok, system, prompt, target, limit, decode_limit):
    example = encode(tok, prompt, target, limit, system)
    require(example is not None, "Supervised example exceeds max_len")
    ids = example["input_ids"]
    answer = tok(target, add_special_tokens=False)["input_ids"] + [tok.eos_token_id]
    boundary = len(ids) - len(answer)
    require(
        boundary > 0
        and len(answer) <= decode_limit
        and tok.eos_token_id not in answer[:-1]
        and ids[boundary:] == answer
        and example["labels"] == [-100] * boundary + answer
        and example["response_mask"] == [0] * boundary + [1] * len(answer),
        "Response mask, EOS or generation budget mismatch",
    )
    return len(ids), len(answer)


def certify_sequences(rows, tok, cfg, mode):
    """Measure the real training encodings including both views and both alternatives."""
    limit = int(cfg.get("train.cipt.max_len"))
    report = {}

    def add(key, system, p, t, cap):
        total, reply = sequence(tok, system, p, t, limit, cap)
        d = report.setdefault(key, dict(n=0, max_tokens=0, max_response=0))
        d["n"] += 1
        d["max_tokens"] = max(d["max_tokens"], total)
        d["max_response"] = max(d["max_response"], reply)

    if mode == "gold":
        for x in compiler_examples(rows):
            add(
                "compiler",
                COMPILER_SYSTEM,
                x["prompt"],
                x["target"],
                int(cfg.get("inference.compiler_max_new_tokens")),
            )
    for r in rows:
        specs = pair_specs(r, mode)
        require(
            planner_examples([r], mode) == [specs[i] for i in (0, 3, 4, 7)],
            "Incorrect planner supervision",
        )
        for i, (p, t) in enumerate(specs):
            if i % 2:
                require(
                    p == specs[i - 1][0] and t != specs[i - 1][1],
                    "Unmatched alternatives",
                )
            add(
                "planner",
                PLANNER_SYSTEM,
                p,
                t,
                int(cfg.get("inference.edit_max_new_tokens")),
            )
    return report
