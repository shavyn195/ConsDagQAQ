"""Join the S7 5090 screening evidence with independent, exact checks on displayed data."""

from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import json
import hashlib
import re

import s7_dataset_screen as screen
from rtmed_s7_quality import weekday_conflict

LOCAL = Path("runs/local4060/dual_v1/s7/data_audit_v1")
DECODER = json.JSONDecoder(parse_float=Decimal)
TYPES = ("products", "flights", "hotels", "restaurants", "activities")
FEATURES = {
    "high-yield": r"\bhigh[ -]yield",
    "recyclable": r"\brecycl",
    "colour": r"\bcolou?r",
    "duplex": r"\b(?:duplex|double.sided|two.sided|both sides)",
    "wireless": r"\bwireless",
    "microphone": r"\b(?:microphone|mic\b)",
    "noise-cancelling": r"\bnoise",
    "offline-play": r"\b(?:offline|without (?:an? )?internet)",
    "streaming": r"\bstream",
    "portable": r"\bportabl",
}

# Targeted S7 review patterns, not a general language verifier. Keep the proposed
# text outside the frozen data and outside the training pipeline.
BINDINGS = [
    (
        r"printer (?:that has|with) wireless|wireless (?:colour )?printer|(?:duplex|colour) printing with wireless",
        "printer",
        None,
        "explicit",
        "I need colour printing and wireless connectivity in the same bundle. They can be on separate products.",
    ),
    (
        r"microphone with wireless|wireless microphone",
        "headset",
        "microphone",
        "explicit",
        "I need a microphone and wireless connectivity somewhere in the bundle. They can be on separate products.",
    ),
    (
        r"portable gear with wireless",
        "console",
        "portable",
        "ambiguous",
        "I need portable gaming gear. I also want wireless connectivity in the bundle, possibly on another item.",
    ),
    (
        r"wireless connectivity and noise-cancelling audio for my commute",
        "headset",
        "noise-cancelling",
        "ambiguous",
        "I need noise-cancelling audio for my commute. I also need wireless connectivity, which can be on a separate product.",
    ),
]


def retail_review(row):
    q = row["query"].casefold()
    selected = json.loads(screen.record(row))["selected"]
    requested = {k for k, pattern in FEATURES.items() if re.search(pattern, q)}
    flags = []
    if requested != set(row["profile"]["required_features"]):
        flags.append("lexical_profile_difference")
    if not requested.issubset({f for s in selected for f in s["features"]}):
        flags.append("missing_feature")
    if not all(p.casefold() in q for p in row["prefs"]):
        flags.append("preference_not_mentioned")
    for pattern, category, feature, kind, proposal in BINDINGS:
        if not re.search(pattern, q):
            continue
        if any(
            s["category"] == category
            and "wireless" in s["features"]
            and (feature is None or feature in s["features"])
            for s in selected
        ):
            continue
        flags.append("wireless_" + kind)
        brand, shop = row["prefs"]
        revision = f"{proposal} Please keep it affordable. I'd prefer {brand} from {shop} if possible."
        if {
            k
            for k, pattern in FEATURES.items()
            if re.search(pattern, revision.casefold())
        } == requested:
            return flags, revision
    return flags, None


def amounts(row):
    """Use prices in the actual prompt, never a regenerated world or float tolerances."""
    db = DECODER.raw_decode(
        row["system_prompt"].split("=== GROUND TRUTH DATABASE ===")[1].lstrip()
    )[0]
    lookup = {k: v for table in TYPES for k, v in db.get(table, {}).items()}
    flags = []
    costs = []
    for side in ("chosen", "rejected"):
        plan = DECODER.raw_decode(row[side]["text"].split("<plan>")[1].lstrip())[0]
        total = Decimal(0)
        for it in plan["items"]:
            ref = lookup[it["db_lookup_key"]]
            total += ref["price"]
            if ref["price"] != it["stated_price"]:
                flags.append(side + "_price")
            if "name" in ref and it["name"] != ref["name"]:
                flags.append(side + "_name")
        if total != plan["total_stated_cost"]:
            flags.append(side + "_total")
        if (total <= Decimal(str(row["profile"]["budget"]))) != row[side]["verdict"][
            "hard"
        ]["cost"]:
            flags.append(side + "_budget")
        costs.append(total)
    return sorted(set(flags)), costs


def omitted_categories(row):
    selected = {s["category"] for s in json.loads(screen.record(row))["selected"]}
    mentions = set(
        re.findall(
            r"\b(printer|console|headset|cartridge)s?\b", row["query"].casefold()
        )
    )
    return sorted(mentions - selected)


def report(payload, rows):
    counters = defaultdict(Counter)
    inspect = []
    for p, y in zip(rows, payload["results"], strict=True):
        code = screen.parse(p, y["raw"]) if y["finish"] == "stop" else "INVALID"
        screen.check(p["id"] == y["id"] and y["code"] == code, "wrong screening result")
        train = "chosen" in p
        group = ("train/" if train else "eval/") + p["domain"]
        c = counters[group]
        c["n"] += 1
        c["screen_" + code] += 1
        flags = []
        proposed_query = None
        if weekday_conflict(p):
            flags.append("weekday_only_weekend")
        if train:
            errors, (win, lose) = amounts(p)
            flags.extend(errors)
            c["amount_or_name_flags"] += bool(errors)
            c["cheaper"] += win < lose
            c["equal_cost"] += win == lose
            if p["domain"] == "retail":
                checks, proposed_query = retail_review(p)
                flags.extend(checks)
                flags.extend(
                    "mentioned_not_selected_" + k for k in omitted_categories(p)
                )
        c["flags_or_screen"] += bool(flags or code != "OK")
        c["date_both"] += int("weekday_only_weekend" in flags and code == "DATE")
        c.update(flags)
        if flags or code != "OK":
            inspect.append(
                dict(
                    id=p["id"],
                    group=group,
                    flags=flags,
                    proposed_query=proposed_query,
                    model=y,
                    record=json.loads(screen.record(p)),
                )
            )
    return dict(counts=counters, review=inspect)


def main():
    path = LOCAL / "screen.json"
    payload = json.loads(path.read_text(encoding="utf8"))
    meta = payload["identity"]
    script = Path(screen.__file__).read_bytes().replace(b"\r\n", b"\n")
    screen.check(
        meta["manifest"] == screen.MANIFEST
        and meta["script"] == hashlib.sha256(script).hexdigest(),
        "identity",
    )
    rows = screen.records()
    result = report(payload, rows)
    proposed = {
        x["id"]: x["proposed_query"] for x in result["review"] if x["proposed_query"]
    }
    original = {p["query"].casefold() for p in rows}
    screen.check(len(set(proposed.values())) == len(proposed), "duplicate proposal")
    for row in rows:
        if row["id"] in proposed:
            q = proposed[row["id"]]
            screen.check(
                q.casefold() not in original
                and retail_review(dict(row, query=q)) == ([], None),
                "unsafe proposal",
            )
    result.update(identity=meta, sha256=screen.digest(path))
    import s7_followup

    changes = []
    for p in rows:
        if p["id"] in proposed:
            reason = next(x["flags"] for x in result["review"] if x["id"] == p["id"])
            new = proposed[p["id"]]
            targets = ["pairs", "sft"]
        elif "chosen" not in p and weekday_conflict(p):
            reason = ["weekday_only_weekend"]
            new = s7_followup.corrected(p)["query"]
            screen.check(not weekday_conflict(dict(p, query=new)), "calendar")
            targets = ["calendar_supplement_only"]
        else:
            continue
        changes.append(
            dict(
                id=p["id"],
                seed=p["seed"],
                domain=p["domain"],
                targets=targets,
                reasons=reason,
                original=p["query"],
                proposal=new,
            )
        )
    (LOCAL / "proposals.json").write_text(
        json.dumps(
            dict(parent=screen.MANIFEST, applied=False, changes=changes),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf8",
    )
    (LOCAL / "review.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(json.dumps(result["counts"], indent=2))


if __name__ == "__main__":
    main()
