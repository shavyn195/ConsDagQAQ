"""Verify the two CM diagnostics. No training or release of S8."""

import json
import sys
from hashlib import sha256
from pathlib import Path

import cm_data_first as task
from cm_data_first import old, screen, check, read, digest
from cm_data_link import D, L, LOCAL, link
from s7_dataset_report import report
from s7_eval4060 import adapter_files, paired, summarize

sys.path.insert(0, str(Path("cmd-dpo/scripts").resolve()))
from s8_queries import query

WORD = "wording_bf16/"
SNAP = link.INBOX / "s7/training/snapshot-1798843764065768600.json"
PRINTER = {f"retail_pair_{i}_minimal" for i in (32300002, 32501113, 32700553)}


def save(path, obj):
    if not path.exists():
        old.write(path, obj)
    check(read(path) == obj, "Changed review " + str(path))
    return digest(path)


def verify_screen(payload, script, root=task.S8, pin=task.PIN):
    meta = payload["identity"]
    check(
        meta["manifest"] == pin
        and meta["script"] == script
        and meta["model"] == screen.MODEL.as_posix()
        and meta["config"] == digest(screen.MODEL / "config.json")
        and meta["precision"] == "bf16"
        and 0 < meta["max_input"] <= 2000,
        "Screen identity",
    )
    previous = screen.ROOT, screen.MANIFEST
    try:
        screen.ROOT, screen.MANIFEST = root, pin
        rows = screen.records()
    finally:
        screen.ROOT, screen.MANIFEST = previous
    for row in rows[1600:]:
        check(
            query(row["domain"], row["seed"], row["profile"], row["prefs"])
            == row["query"],
            "Held-out query",
        )
    result = report(payload, rows)
    flagged = {x["id"]: x["flags"] for x in result["review"] if x["flags"]}
    check(
        flagged == {k: ["mentioned_not_selected_printer"] for k in PRINTER},
        "New deterministic flag",
    )
    for row in rows:
        if row["id"] in PRINTER:
            check(
                "cartridge" in row["query"]
                and "for my printer" in row["query"]
                and any(
                    s["category"] == "cartridge"
                    for s in json.loads(screen.record(row))["selected"]
                ),
                "Printer context",
            )
    result["identity"] = meta
    return result


def collect(cmd, sftp, files):
    expected = ["screen.json", WORD + "design.json"] + [
        WORD + j + ".json" for j in old.JOBS
    ]
    pinned = {k: sha256(v).hexdigest() for k, v in files.items()}
    listing = cmd(
        f"""set -eu
sha256sum --quiet -c {D}/source.sha256
sha256sum --quiet -c {L}/s8.sha256
test "$(cat {D}/screen.rc)" = 0
sha256sum {D}/source.sha256 {D}/screen.json {screen.MODEL.as_posix()}/config.json
find {D}/wording_bf16 -name '*.json' -type f -exec sha256sum {{}} +"""
    )
    remote = {p: h for h, p in (l.split() for l in listing.splitlines())}
    for path in (D + "/source.sha256", D + "/" + WORD + "design.json"):
        check(pinned[path] == remote[path], "Wrong source or design")
    check(
        remote[screen.MODEL.as_posix() + "/config.json"]
        == digest(screen.MODEL / "config.json"),
        "Base model",
    )
    found = {}
    for name in expected:
        src = D + "/" + name
        if src not in remote:
            continue
        path = LOCAL / name
        if not path.exists():
            path.parent.mkdir(exist_ok=True, parents=True)
            tmp = path.with_suffix(".incoming")
            sftp.get(link.BASE + "/" + src, str(tmp))
            check(digest(tmp) == remote[src], "Transfer " + name)
            tmp.replace(path)
        check(digest(path) == remote[src], "File changed " + name)
        found[name] = remote[src]
    result = verify_screen(
        read(LOCAL / "screen.json"), pinned[D + "/s7_dataset_screen.py"]
    )
    screen_sha = save(LOCAL / "review.json", result)
    print("S8", found["screen.json"], json.dumps(result["counts"]), flush=True)
    print("Wording", len(found) - 2, "/", len(old.JOBS), flush=True)
    if set(found) != set(expected):
        return
    cmd(
        f"""set -eu
for f in {D}/{{worker,screen,wording}}.rc; do test "$(cat "$f")" = 0; done"""
    )
    finish(found, pinned, screen_sha)


def verify_outputs(obj, identity, groups):
    check(obj["identity"] == identity, "Adapter or design")
    ys = obj["outputs"]
    check(
        all(
            o["finish"] in {"length", "stop"} and 0 <= o["tokens"] <= 2048
            for items in ys.values()
            for o in items
        ),
        "Response length",
    )
    check(old.score(groups, ys) == obj["metrics"], "Score mismatch")
    outputs = [
        dict(
            id=a["id"],
            original=a["output"],
            rewrite=b["output"],
            tokens=[a["tokens"], b["tokens"]],
        )
        for a, b in zip(ys["original"], ys["rewrite"], strict=True)
    ]
    return summarize(
        list(zip(groups["original"], groups["rewrite"], strict=True)), outputs
    )


def finish(found, pinned, screen_sha):
    _, groups = task.design()
    scores, rows, comparisons = {}, {}, {}
    for job in old.JOBS:
        adapter = {}
        if job != "base":
            seed, arm = job.split("/")
            adapter = {
                k: v.name for k, v in adapter_files(SNAP, int(seed[-1]), arm).items()
            }
        ident = dict(
            job=job,
            adapter=adapter,
            design=found[WORD + "design.json"],
            code=pinned[D + "/s7_followup.py"],
        )
        scores[job], rows[job] = verify_outputs(
            read(LOCAL / (WORD + job + ".json")), ident, groups
        )
        print(job, [scores[job][part]["pr"] for part in groups])
    for i in range(3):
        for arm in ("sft", "dpo_plain"):
            key = f"seed{i}/{arm}"
            comparisons[key] = {
                part: paired(rows[key][idx], rows[f"seed{i}/cm_dpo"][idx])
                for idx, part in enumerate(groups)
            }
    print(
        "Review",
        save(
            LOCAL / "decision.json",
            dict(
                hashes=found,
                s8_review=screen_sha,
                s7_wording=scores,
                s7_paired=comparisons,
                release_s8=False,
            ),
        ),
    )
