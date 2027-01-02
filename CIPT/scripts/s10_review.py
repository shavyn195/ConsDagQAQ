"""Bind the S10c semantic review to its exact frozen inputs. Does not start training."""

import json
import re
from collections import Counter
from datetime import date
from hashlib import sha256
from pathlib import Path
from s10_repair import (
    OUT,
    PARENT,
    REPORT,
    MANIFEST,
    WIRELESS,
    MIC,
    check,
    verified,
    rev,
    improve,
    amounts,
    weekday_conflict,
)
from s10_controls import PIN
from s7_dataset_report import FEATURES, omitted_categories
from cm_s9_gate import validate_rows
from cm_data_review import verify_screen, save, PRINTER
import s7_dataset_screen as screen
import s10_second as second
from dual_readout import digest, read


def duration(row):
    p = row["profile"]
    n = (
        date.fromisoformat(p["end_date"]) - date.fromisoformat(p["start_date"])
    ).days + 1
    check(n == p["days"] > 0 and not weekday_conflict(row), row["id"])
    words = dict(
        zip("one two three four five six seven eight nine ten".split(), range(1, 11))
    )
    terms = re.findall(
        r"\b(\d+|" + "|".join(words) + r")[ -]days?\b", row["query"].casefold()
    )
    check(all(str(words.get(x, x)) == str(n) for x in terms), row["id"])
    return dict(days=n, explicit_days=terms)


def support(row, items):
    q = row["query"].casefold()
    check(
        not re.search(
            r"\b(?:separate|standalone|stand-alone|dedicated|external) mic", q
        ),
        row["id"],
    )
    if row.get("seed") in MIC:
        check(
            "a headset with a microphone" in q
            and any(
                x["category"] == "headset" and "microphone" in x["features"]
                for x in items
            ),
            row["id"],
        )
    required = set(row["profile"]["required_features"])
    check(required == {k for k, v in FEATURES.items() if re.search(v, q)}, row["id"])
    matches = {
        k: [s["name"] for s in items if k in s["features"]] for k in sorted(required)
    }
    check(all(matches.values()), row["id"])
    if "wireless" in required:
        open_bundle = (
            any(v in row["query"] for v in WIRELESS)
            or row.get("query_source") == "s8_bundle_clarification"
        )
        if not open_bundle:
            for kind, attrs in [
                ("printer", {"duplex", "colour"}),
                ("headset", {"microphone", "noise-cancelling"}),
            ]:
                if required & attrs:
                    check(
                        any(
                            s["category"] == kind
                            and (required & attrs) | {"wireless"} <= set(s["features"])
                            for s in items
                        ),
                        row["id"],
                    )
    return matches


def ledger():
    meta = json.loads(verified(OUT / "manifest.json", PIN))
    parent = json.loads(verified(PARENT / "manifest.json", MANIFEST))
    check(
        meta["parent"] == MANIFEST
        and meta["sha256"]["eval.jsonl"] == parent["sha256"]["eval.jsonl"],
        "lineage",
    )
    rows, held, sft = (
        [json.loads(l) for l in verified(OUT / name, meta["sha256"][name]).splitlines()]
        for name in ("pairs.jsonl", "eval.jsonl", "sft.jsonl")
    )
    changes = json.loads(verified(REPORT / "changes.json", meta["changes_sha256"]))
    validate_rows(rows)
    for r, t, c in zip(rows, sft, changes, strict=True):
        check(
            r["id"] == c["id"]
            and r["query"] == t["query"]
            and r["chosen"]["text"] == t["target"],
            "SFT",
        )
        w = rev.parse(r["chosen"]["text"], r["domain"])
        check(
            improve(r, rev.world(r["domain"], r["seed"]), w).render() == w.render(),
            "remaining improvement " + r["id"],
        )
    payload = read(REPORT / "screen.json")
    script = sha256(
        Path(screen.__file__).read_bytes().replace(b"\r\n", b"\n")
    ).hexdigest()
    review = verify_screen(payload, script, OUT, PIN)
    check(review == read(REPORT / "review.json"), "review changed")
    counts = Counter()
    checks = []
    for r, y in zip(rows + held, payload["results"], strict=True):
        detail = dict(id=r["id"], code=y["code"], request=r["query"])
        train = "chosen" in r
        if train:
            flags, costs = amounts(r)
            check(not flags, r["id"])
            detail["costs"] = list(map(str, costs))
        if r["domain"] == "travel":
            detail.update(duration(r))
            kind = "calendar"
        elif train:
            selected = json.loads(screen.record(r))["selected"]
            detail["coverage"] = support(r, selected)
            detail["categories"] = [s["category"] for s in selected]
            absent = omitted_categories(r)
            check(
                not absent or (absent == ["printer"] and r["id"] in PRINTER), "category"
            )
            detail["existing_device"] = absent
            detail["preference_hits"] = {
                p: [s["name"] for s in selected if p in (s["brand"], s["retailer"])]
                for p in r["prefs"]
            }
            kind = "bundle"
        else:
            # verify_screen also compares every held request to its deterministic renderer.
            check("selected" not in json.loads(screen.record(r)), r["id"])
            detail["profile"] = r["profile"]
            kind = "request_only"
        counts[kind + "/" + y["code"]] += 1
        checks.append(detail)
    challenge = read(REPORT / "second.json")
    variants = second.cases(rows + held, payload)
    labels = challenge["labels"]
    check(
        challenge["screen"] == digest(REPORT / "screen.json")
        and challenge["script"]
        == sha256(
            Path(second.__file__).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        and challenge["model"] == payload["identity"]["model"]
        and set(labels) == set(variants)
        and all(v in ("A", "B", "C") for v in labels.values()),
        "challenge identity",
    )
    counts2 = Counter(k.split("/")[-1] + "/" + v for k, v in labels.items())
    check(counts2 == challenge["counts"], "challenge totals")
    for detail in checks:
        for suffix in ("source", "omission"):
            k = detail["id"] + "/" + suffix
            if k in labels:
                detail[suffix] = dict(
                    label=labels[k], missing=second.missing(variants[k])
                )
    return dict(
        manifest=PIN,
        challenge=digest(REPORT / "second.json"),
        challenge_counts=counts2,
        screen=digest(REPORT / "screen.json"),
        counts=counts,
        training_authorized=False,
        scope="rule evidence only; does not overturn semantic judgments",
        records=checks,
    )


if __name__ == "__main__":
    result = ledger()
    print(save(REPORT / "ledger.json", result), result["counts"])
