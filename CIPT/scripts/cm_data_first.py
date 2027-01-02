"""5090-only CM data checks, isolated from all model training directories."""

import json
import sys
from pathlib import Path
from hashlib import sha256
import s7_followup as old
import s7_dataset_screen as screen
from s7_followup import check, read, digest
import s7_wording

ROOT = Path("logs/rtx5090_v1/cm_data_first_v1")
WORD = ROOT / "wording_bf16"
S8 = Path("data/processed/rtx5090_v1/rtmed_s8_1600")
TRAIN = ROOT.parent / S8.name
PIN = "dcb8dc0c2791de9b6a891b81efd4d4412010280e79e4285824d1db18515eed5a"
HOLD = "CM DATA FIRST v1 pause at stage boundary"


def active():
    check(
        (ROOT / "hold").samefile(TRAIN / "STOP")
        and (ROOT / "hold").read_text().strip() == HOLD,
        "Changed hold",
    )
    check(
        not any(
            p.exists()
            for p in (
                ROOT / "STOP",
                WORD / "STOP",
                S8 / "PAUSE",
                ROOT.parent / "launch/STOP_AFTER_PHASE",
                ROOT.parent / "launch/dual.cancel",
            )
        ),
        "Paused",
    )
    check(
        all(
            (ROOT.parent / p / "STOP").exists()
            for p in ("cipt_after_s7", "s7_data_audit_v1")
        ),
        "CIPT hold",
    )
    check(digest(S8 / "manifest.json") == PIN, "S8 manifest")
    check(
        read(TRAIN / "check.json")["sha256"] == read(S8 / "manifest.json")["sha256"],
        "S8 audit",
    )
    check((TRAIN / "check.rc").read_text().strip() == "0", "Audit failed")


def design():
    pairs = s7_wording.frozen()
    source = [
        dict(
            id=a["id"],
            domain=a["domain"],
            original=a["query"],
            rewrite=b["query"],
            system_sha256=sha256(a["system_prompt"].encode()).hexdigest(),
        )
        for a, b in pairs
    ]
    return dict(
        manifest=old.MANIFEST,
        precision="BF16",
        engine="vllm",
        jobs=old.JOBS,
        max_new=2048,
        pairs=source,
    ), dict(original=[a for a, b in pairs], rewrite=[b for a, b in pairs])


def run(action):
    active()
    if action == "screen":
        screen.ROOT = S8
        screen.MANIFEST = PIN
        screen.OUT = ROOT
        screen.run()
    elif action == "wording":
        check((ROOT / "screen.rc").read_text().strip() == "0", "Missing data screen")
        meta, groups = design()
        check(meta == read(WORD / "design.json"), "Changed design")
        check(old.primary_ready(), "Missing S7")
        old.OUT = WORD
        old.infer(groups)
    elif action == "check":
        check(design()[0] == read(WORD / "design.json"), "Wrong data")
        for job in old.JOBS:
            old.adapter(job)
        check(old.primary_ready(), "Missing S7")
        screen.ROOT = S8
        screen.MANIFEST = PIN
        print(
            "Verified",
            len(screen.records()),
            "S8 rows and",
            len(old.JOBS),
            "wording arms",
        )
    else:
        raise ValueError(action)


if __name__ == "__main__":
    run(sys.argv[1])
