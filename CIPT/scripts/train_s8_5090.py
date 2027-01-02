"""Run CM only, after a pinned local release and matching server replay."""

import hashlib
import json
from pathlib import Path
import shutil
from train_s7_5090 import run_checked, require, LOCK

TAG = "rtmed_s8_1600"
DATA = Path("data/processed/rtx5090_v1") / TAG
LOG = Path("logs/rtx5090_v1") / TAG
CONF = LOG / "rtx5090/device.yaml"
MANIFEST = "dcb8dc0c2791de9b6a891b81efd4d4412010280e79e4285824d1db18515eed5a"
EVIDENCE = "9562e7d71acbd65a2a0345eff0163c2740c21ad4ddadefa0d829a571a78961d8"


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def guard(expected):
    require(
        expected == MANIFEST == digest(DATA / "manifest.json"), "Unapproved release"
    )
    meta = json.loads((DATA / "manifest.json").read_bytes())
    for name, h in meta["sha256"].items():
        require(h == digest(DATA / name), "Changed " + name)
    require(digest(LOG / "evidence.json") == EVIDENCE, "Local audit changed")
    require(
        all(
            (LOG.parent / p / "STOP").exists()
            for p in ("cipt_after_s7", "s7_data_audit_v1")
        ),
        "CIPT hold missing",
    )
    require(
        not any(
            p.exists()
            for p in (
                LOG / "STOP",
                DATA / "PAUSE",
                LOG.parent / "launch/STOP_AFTER_PHASE",
                LOG.parent / "launch/dual.cancel",
            )
        ),
        "Stopped",
    )
    require(shutil.disk_usage(".").free >= 6 * 2**30, "Reserve 6 GiB for data volume")
    return meta


def canonical(audit):
    # Only absolute tokenizer paths differ between the Windows and Linux hosts.
    result = json.loads(json.dumps(audit))
    for section in [result, *result["pair_distribution"].values()]:
        path = section.pop("tokenizer").replace(chr(92), "/")
        require(
            path.rstrip("/").endswith("/Qwen3-4B-Instruct-2507"), "Tokenizer mismatch"
        )
    return result


def compare_audit(remote):
    local = json.loads((LOG / "evidence.json").read_bytes())
    require(
        local["manifest"] == MANIFEST and not local["supervision"]["pair_review_flags"],
        "Training semantics",
    )
    require(canonical(remote) == canonical(local["audit"]), "Different server audit")
    print("Local and remote CM data audits match", MANIFEST, flush=True)


if __name__ == "__main__":
    import argparse
    import fcntl

    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest-sha256", required=True)
    args = parser.parse_args()
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run_checked(
            args.manifest_sha256,
            DATA,
            LOG,
            TAG,
            CONF,
            guard,
            LOG / "audit_data.py",
            compare_audit=compare_audit,
        )
