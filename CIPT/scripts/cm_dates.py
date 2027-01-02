"""Two training-only changes on the frozen S8 parent, independent of model scores."""

from datetime import date
import re

from dual_readout import records, require, digest, read

PARENT = "dcb8dc0c2791de9b6a891b81efd4d4412010280e79e4285824d1db18515eed5a"
EDITS = {
    32002248: ("ending within a couple of days", "ending on the fourth day", 4),
    32022724: ("ideally within a couple of days from now", "over three days", 3),
}


def clarify(row):
    before, after, days = EDITS[row["seed"]]
    p = row["profile"]
    span = (
        date.fromisoformat(p["end_date"]) - date.fromisoformat(p["start_date"])
    ).days + 1
    require(
        row["domain"] == "travel"
        and days == p["days"] == span
        and row["query"].count(before) == 1,
        "Wrong duration source",
    )
    row.update(
        query=row["query"].replace(before, after),
        query_source="s9_date_clarification",
        query_basis="profile_calendar",
    )


def correct_dates(pairs, sft, held, parent):
    require(digest(parent / "manifest.json") == PARENT, "Changed S8")
    for name, rows in (("pairs", pairs), ("sft", sft), ("eval", held)):
        path = parent / (name + ".jsonl")
        require(
            digest(path) == read(parent / "manifest.json")["sha256"][path.name]
            and list(records(path)) == rows,
            "Not S8",
        )
    changed = set()
    for p, t in zip(pairs, sft, strict=True):
        require(
            (p["domain"], p["seed"], p["query"])
            == (t["domain"], t["seed"], t["query"]),
            "Mismatched SFT",
        )
        if p["domain"] == "travel" and p["seed"] in EDITS:
            clarify(p)
            clarify(t)
            changed.add(p["seed"])
        require(
            not re.search(r"\bcouple of days\b", p["query"], re.I),
            "Unresolved duration",
        )
    require(
        changed == set(EDITS)
        and len({r["query"].casefold() for r in pairs}) == len(pairs)
        and not {r["query"].casefold() for r in held}.intersection(
            r["query"].casefold() for r in pairs
        ),
        "Duplicate or missing change",
    )
